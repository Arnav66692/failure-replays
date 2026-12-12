open Bin_prot

(* Hex keeps the TSV transport independent of text encoding on both backends. *)
let unhex s =
  let digit = function
    | '0' .. '9' as c -> Char.code c - Char.code '0'
    | 'a' .. 'f' as c -> Char.code c - Char.code 'a' + 10
    | _ -> invalid_arg "expected lowercase hex"
  in
  if String.length s mod 2 <> 0 then invalid_arg "odd hex length";
  Bytes.init (String.length s / 2) (fun i ->
    Char.chr ((digit s.[2 * i] lsl 4) lor digit s.[2 * i + 1]))

let hex length get =
  let digits = "0123456789abcdef" in
  String.init (2 * length) (fun i ->
    let byte = Char.code (get (i / 2)) in
    digits.[if i mod 2 = 0 then byte lsr 4 else byte land 15])

let hex_bytes b = hex (Bytes.length b) (Bytes.get b)
let hex_string s = hex (String.length s) (String.get s)

let nested =
  let open Type_class in
  bin_triple bin_int (bin_list (bin_option bin_bytes)) bin_string

let parse_nested s =
  let item s =
    if s = "-" then None
    else if String.starts_with ~prefix:"+" s then
      Some (unhex (String.sub s 1 (String.length s - 1)))
    else invalid_arg "expected '-' or '+' followed by hex"
  in
  match String.split_on_char ':' s with
  | [number; items; tail] ->
    let values =
      if items = "" then [] else List.map item (String.split_on_char ',' items)
    in
    int_of_string number, values, Bytes.to_string (unhex tail)
  | _ -> invalid_arg "expected int:options:string"

let render_nested (number, items, tail) =
  let item = function None -> "-" | Some b -> "+" ^ hex_bytes b in
  String.concat ":"
    [string_of_int number; String.concat "," (List.map item items); hex_string tail]

let filled length fill =
  let buf = Common.create_buf length in
  Bigarray.Array1.fill buf fill;
  buf

let probe out id start suffix fill wire (codec : 'a Type_class.t) render value =
  let size = codec.writer.size value in
  let length = Bytes.length wire in
  if length = 0 then invalid_arg "empty reference wire";
  (* Size the destination from the independent wire, so a wrong sizer cannot
     silently move the suffix. Snapshot the buffer and source before reading. *)
  let dst = filled (start + length + suffix) fill in
  let stop = codec.writer.write dst ~pos:start value in
  let snapshot = hex (Common.buf_len dst) (Bigarray.Array1.get dst) in
  let source = render value in
  let read buf =
    let pos_ref = ref start in
    let decoded = codec.reader.read buf ~pos_ref in
    !pos_ref, render decoded
  in
  let read_stop, decoded = read dst in
  (* Never feed the reference through the blit functions under test. Each
     reference read has a fresh buffer with no readable suffix. *)
  let reference n =
    let buf = filled (start + n) fill in
    for i = 0 to n - 1 do
      buf.{start + i} <- Bytes.get wire i
    done;
    buf
  in
  let ref_stop, ref_decoded = read (reference length) in
  let truncated = reference (length - 1) in
  let truncation =
    match codec.reader.read truncated ~pos_ref:(ref start) with
    | exception Common.Buffer_short -> "short"
    | _ -> "accepted"
  in
  Printf.fprintf out "%s\t%d\t%d\t%s\t%d\t%s\t%s\t%d\t%s\t%s\n%!"
    id size stop snapshot read_stop decoded source ref_stop ref_decoded truncation

let run_case out id = function
  | [kind; start; suffix; fill; value; wire] ->
    let start = int_of_string start and suffix = int_of_string suffix in
    if start < 0 || suffix < 0 then invalid_arg "negative buffer guard";
    let fill = Char.chr (int_of_string fill) in
    let wire = unhex wire in
    let run codec = probe out id start suffix fill wire codec in
    (match kind with
     | "bytes" -> run Type_class.bin_bytes hex_bytes (unhex value)
     | "string" -> run Type_class.bin_string hex_string (Bytes.to_string (unhex value))
     | "nested" -> run nested render_nested (parse_nested value)
     | _ -> invalid_arg "unknown case kind")
  | _ -> invalid_arg "expected seven TSV fields"

let run_line out () line =
  match String.split_on_char '\t' line with
  | [] -> invalid_arg "missing case id"
  | id :: fields ->
    try run_case out id fields with exn ->
      Printf.eprintf "case %s: %s\n%!" id (Printexc.to_string exn);
      exit 1

let () =
  match Sys.argv with
  | [| _; input; output |] ->
    In_channel.with_open_bin input (fun src ->
      Out_channel.with_open_bin output (fun dst ->
        In_channel.fold_lines (run_line dst) () src))
  | _ ->
    prerr_endline "usage: wire_probe INPUT.tsv OUTPUT.tsv";
    exit 2
