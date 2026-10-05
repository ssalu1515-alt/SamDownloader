#ifndef SAMDL_PYTHON_RUNTIME_H
#define SAMDL_PYTHON_RUNTIME_H

/// Starts the embedded Python interpreter from the app bundle and runs `code`.
/// Blocks for as long as the code runs (SamDownloader's local server: forever).
/// Returns non-zero if Python couldn't start or the code raised.
int samdl_python_run(const char *resource_path, const char *code);

#endif
