# Independent base-R check of the M4 Hourly point forecast scores.
# Definitions: Mcompetitions/M4-methods, Benchmarks and Evaluation.R (6c1067e).
args <- commandArgs(trailingOnly = TRUE)
if (!length(args) %in% c(2L, 3L)) {
  stop("usage: Rscript --vanilla verify_m4.R DATA FORECASTS [REFERENCE_CSV]")
}
ids <- paste0("H", 1:414)
forecast_header <- c("id", paste0("F", 1:48))

read_panel <- function(path, header, all_frequencies = FALSE) {
  lines <- readLines(path, warn = FALSE)
  if (all_frequencies) {
    lines <- c(lines[1], grep('^"?H[0-9]+"?,', lines, value = TRUE))
  }
  panel <- read.csv(text = lines, colClasses = "character", check.names = FALSE,
                    row.names = NULL, fill = FALSE, na.strings = "")
  if (!identical(names(panel), header) || nrow(panel) != 414 ||
      !setequal(panel[[1]], ids)) {
    stop("Unexpected columns, missing or duplicate Hourly series in ", path)
  }
  values <- as.matrix(panel[match(ids, panel[[1]]), -1])
  present <- !is.na(values)
  storage.mode(values) <- "double"
  if (any(!is.finite(values[present]))) stop("Invalid measurement in ", path)
  if (length(header) == 49 && any(!present)) stop("Missing prediction or target in ", path)
  values
}

training <- read_panel(file.path(args[1], "train.csv"), paste0("V", 1:961))
actual <- read_panel(file.path(args[1], "test.csv"), paste0("V", 1:49))
predicted <- read_panel(args[2], forecast_header)
scales <- apply(training, 1, function(x) {
  n <- sum(!is.na(x))
  if (!n %in% c(700, 960) || anyNA(x[seq_len(n)])) stop("Invalid training history")
  mean(abs(diff(x[seq_len(n)], lag = 24)))
})
if (any(!is.finite(scales) | scales <= 0)) stop("Undefined MASE scale")

metrics <- function(f) {
  error <- abs(actual - f)
  denom <- abs(actual) + abs(f)
  if (any(denom == 0)) stop("Undefined sMAPE")
  c(sMAPE = mean(rowMeans(200 * error / denom)), MASE = mean(rowMeans(error) / scales))
}
archives <- c(naive2 = "naive2.csv", entry_238 = "238.csv", entry_118 = "118.csv")
others <- vapply(archives, function(name) {
  metrics(read_panel(file.path(args[1], name), forecast_header, TRUE))
}, c(sMAPE = 0, MASE = 0))
scores <- rbind(model = metrics(predicted), t(others))
ratios <- sweep(scores, 2, scores["naive2", ], "/")
scores <- cbind(scores, OWA = rowMeans(ratios))
if (any(!is.finite(scores))) stop("Nonfinite score")
print(scores, digits = 12)
if (length(args) == 3L) {
  expected <- as.matrix(read.csv(args[3], row.names = 1))
  if (!identical(dimnames(scores), dimnames(expected)) || !is.numeric(expected) ||
      any(!is.finite(expected)) || any(abs(scores - expected) > 1e-6)) {
    stop("The two implementations disagree by more than 0.000001")
  }
}
