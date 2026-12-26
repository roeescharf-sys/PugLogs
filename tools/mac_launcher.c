/* The program inside PugLogs.app (built by tools/make_mac_app.sh): runs the PugLogs app from its
 * source folder, companion/app.py, with the app's Python environment (companion/.venv), in this
 * process. macOS then sees PugLogs, not bash or python: one PugLogs icon in the Dock, and it can
 * ask once for access to the folder the source is in (a script there is refused without asking).
 * COMPANION (the companion folder) is set when compiling; RUN_FILE defaults to its app.py. */
#include <Python.h>
#include <limits.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#ifndef RUN_FILE
#define RUN_FILE COMPANION "/app.py"
#endif

/* The app's output goes to ~/.config/puglogs/puglogs.log, like the packaged app's. The session
 * before is kept as puglogs.previous.log; error reports include both. */
static void log_to_file(void)
{
	const char *home = getenv("HOME");
	char dir[PATH_MAX], log[PATH_MAX], previous[PATH_MAX];

	if (!home)
		return;
	snprintf(dir, sizeof dir, "%s/.config", home);
	mkdir(dir, 0755);
	snprintf(dir, sizeof dir, "%s/.config/puglogs", home);
	mkdir(dir, 0755);
	snprintf(log, sizeof log, "%s/puglogs.log", dir);
	snprintf(previous, sizeof previous, "%s/puglogs.previous.log", dir);
	rename(log, previous);
	if (freopen(log, "w", stdout))
		dup2(fileno(stdout), fileno(stderr));
}

int main(int argc, char **argv)
{
	PyStatus status;
	PyConfig config;
	char *args[64];
	int n = 0;

	log_to_file();
	if (chdir(COMPANION) != 0) {
		perror("PugLogs: can't open " COMPANION);
		return 1;
	}
	PyConfig_InitPythonConfig(&config);
	config.parse_argv = 0;
	/* The environment's python as sys.executable: Python finds .venv/pyvenv.cfg from it and uses
	 * the environment's packages. */
	status = PyConfig_SetBytesString(&config, &config.executable, COMPANION "/.venv/bin/python");
	if (PyStatus_Exception(status))
		goto fail;
	status = PyConfig_SetBytesString(&config, &config.run_filename, RUN_FILE);
	if (PyStatus_Exception(status))
		goto fail;
	/* sys.argv: the script, then anything passed with "open --args" (not macOS's own -psn_ ones). */
	args[n++] = (char *)RUN_FILE;
	for (int i = 1; i < argc && n < 64; i++)
		if (strncmp(argv[i], "-psn_", 5) != 0)
			args[n++] = argv[i];
	status = PyConfig_SetBytesArgv(&config, n, args);
	if (PyStatus_Exception(status))
		goto fail;
	status = Py_InitializeFromConfig(&config);
	if (PyStatus_Exception(status))
		goto fail;
	PyConfig_Clear(&config);
	return Py_RunMain();

fail:
	PyConfig_Clear(&config);
	Py_ExitStatusException(status);
}
