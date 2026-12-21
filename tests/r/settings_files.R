# Helper for tests/test_settings_r.py: reads and writes settings files with
# the codeminer R package, so the tests can check both clients agree.
#
#   Rscript settings_files.R redump <in.json> <out.json>
#     Read a settings file and write its layers back with R's writer
#     (provenance kept as read). Writes "ERROR <class>" if R refuses it.
#
#   Rscript settings_files.R write <dir>
#     Build the dummy database, set the options and write
#     <dir>/metadata.json (the table metadata, as the API serves it) and
#     <dir>/settings.json.

args <- commandArgs(trailingOnly = TRUE)
suppressPackageStartupMessages(library(codeminer))

redump <- function(input, output) {
  x <- tryCatch(
    suppressWarnings(read_codeminer_settings(input)),
    error = function(e) e
  )
  if (inherits(x, "error")) {
    writeLines(paste("ERROR", class(x)[[1]]), output)
    return(invisible())
  }
  text <- codeminer:::settings_json(
    x$settings,
    x$resolved,
    description = x$description,
    provenance = x$provenance
  )
  codeminer:::write_settings_text(text, output)
}

write_example <- function(dir) {
  suppressMessages(create_dummy_database())
  metadata <- get_codeminer_metadata()
  jsonlite::write_json(
    list(result = metadata),
    file.path(dir, "metadata.json"),
    dataframe = "rows",
    na = "null",
    null = "null",
    auto_unbox = TRUE,
    digits = NA
  )
  options(
    codeminer.lookup_version = c("ICD-10" = "UKB v4"),
    codeminer.map_version = c("ICD-10 > Read v3" = "UKB v4"),
    codeminer.col_filters = list(
      mapping = list(
        "Read v3 > ICD-10" = list(
          mapping_status = c("E", "G"),
          refine_flag = NA,
          element_num = character()
        )
      ),
      relationship = list("ICD-10" = NA)
    )
  )
  write_codeminer_settings(
    file.path(dir, "settings.json"),
    description = "Café – exact maps {braces}",
    metadata = metadata,
    source = "r-test"
  )
}

switch(
  args[[1]],
  redump = redump(args[[2]], args[[3]]),
  write = write_example(args[[2]])
)
