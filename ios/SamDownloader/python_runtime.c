// Embeds CPython following https://docs.python.org/3/using/ios.html
// (UTF-8 mode, unbuffered stdio, no bytecode writing, isolated config, bundle paths).
#include "python_runtime.h"

#include <Python.h>
#include <stdio.h>

static int append_path(PyConfig *config, const char *resource_path, const char *relative) {
    char path[4096];
    snprintf(path, sizeof path, "%s/%s", resource_path, relative);
    wchar_t *wide = Py_DecodeLocale(path, NULL);
    if (!wide) return -1;
    PyStatus status = PyWideStringList_Append(&config->module_search_paths, wide);
    PyMem_RawFree(wide);
    return PyStatus_Exception(status) ? -1 : 0;
}

int samdl_python_run(const char *resource_path, const char *code) {
    PyStatus status;

    PyPreConfig preconfig;
    PyPreConfig_InitIsolatedConfig(&preconfig);
    preconfig.utf8_mode = 1;
    status = Py_PreInitialize(&preconfig);
    if (PyStatus_Exception(status)) {
        fprintf(stderr, "SamDownloader: Python pre-init failed: %s\n", status.err_msg);
        return 1;
    }

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.buffered_stdio = 0;
    config.write_bytecode = 0;
    config.install_signal_handlers = 1;
    config.module_search_paths_set = 1;

    char home[4096];
    snprintf(home, sizeof home, "%s/python", resource_path);
    status = PyConfig_SetBytesString(&config, &config.home, home);
    if (PyStatus_Exception(status)) goto fail;

    char stdlib[64], dynload[96];
    snprintf(stdlib, sizeof stdlib, "python/lib/python%d.%d", PY_MAJOR_VERSION, PY_MINOR_VERSION);
    snprintf(dynload, sizeof dynload, "python/lib/python%d.%d/lib-dynload", PY_MAJOR_VERSION, PY_MINOR_VERSION);
    if (append_path(&config, resource_path, stdlib) ||
        append_path(&config, resource_path, dynload) ||
        append_path(&config, resource_path, "app") ||
        append_path(&config, resource_path, "app_packages")) {
        PyConfig_Clear(&config);
        fprintf(stderr, "SamDownloader: couldn't set Python paths\n");
        return 1;
    }

    status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        fprintf(stderr, "SamDownloader: Python init failed: %s\n", status.err_msg);
        return 1;
    }
    return PyRun_SimpleStringFlags(code, NULL) == 0 ? 0 : 2;

fail:
    PyConfig_Clear(&config);
    fprintf(stderr, "SamDownloader: Python config failed: %s\n", status.err_msg);
    return 1;
}
