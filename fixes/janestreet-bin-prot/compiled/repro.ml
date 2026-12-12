open Bin_prot

let hex buf =
  String.init (Bigarray.Array1.dim buf) (fun i -> buf.{i})
  |> String.to_seq
  |> Seq.map (fun c -> Printf.sprintf "%02x" (Char.code c))
  |> List.of_seq
  |> String.concat " "

let () =
  let buf = Common.create_buf 6 in
  Bigarray.Array1.fill buf '.';
  let payload = Bytes.of_string "A\000\255" in
  let stop = Write.bin_write_bytes buf ~pos:1 payload in
  let pos_ref = ref 1 in
  let decoded = Read.bin_read_bytes buf ~pos_ref in
  let roundtrip = Bytes.equal decoded payload && !pos_ref = stop in
  Printf.printf "stop=%d bytes=[%s] roundtrip=%b\n" stop (hex buf) roundtrip;
  let serialized = stop = 5 && hex buf = "2e 03 41 00 ff 2e" && roundtrip in
  Bigarray.Array1.fill buf '.';
  Common.blit_bytes_buf ~src_pos:1 (Bytes.of_string "xA\000\255y") ~dst_pos:2 buf ~len:3;
  Printf.printf "offset copy=[%s]\n" (hex buf);
  let offsets = hex buf = "2e 2e 41 00 ff 2e" in
  Bigarray.Array1.fill buf '.';
  Common.blit_string_buf ~src_pos:1 "xA\000\255y" ~dst_pos:2 buf ~len:3;
  let string_ok = hex buf = "2e 2e 41 00 ff 2e" in
  Printf.printf "string control=%b\n%!" string_ok;
  if not (serialized && offsets && string_ok) then exit 1
