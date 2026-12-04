
### Introduction

This directory contains common functions for coding OEP installer components. 

### Linux OS Common Functions

| Function Name |  Description |
|:--------------|:-------------|
|[`ensure_disk_size`](linux/ensure_disk_size)|Check disk size and fail if free disk size is less than specified. The unit size is `MB`. |
|[`ensure_fetch`](linux/ensure_fetch)|Robustly fetch an URL and save to a file or to `stdout`.|
|[`ensure_git`](linux/ensure-git)|Git clone or export to a directory. Support full git clone or sparse clone.|
|[`ensure_group_add`](linux/ensure_group_add)|Robustly create specified groups and add the current user to the groups.|
|[`ensure_hf_token`](linux/ensure_hf_token)|Check if specified models are gated. If so, search a list of know locations for `HF_TOKEN` and export if as environment variable.|
|[`ensure_ip`](linux/ensure_ip)|Return the current host IP address.|
|[`ensure_ports_open`](linux/ensure_ports_open)|Check network port status. If any of the ports is not open (listenable), try terminating the listening process.|
|[`ensure_parse_module_options`](linux/ensure_parse)|Return global options, the module list, `--`, and another module's options in handler format.|
|[`ensure_parse_option`, `ensure_parse_value_option`](linux/ensure_parse)|Parse flags and values from supplied arguments.|
|[`ensure_project_path`](linux/ensure_project_path)|Return the component workspace path.|
|[`ensure_prop`](linux/ensure_prop)|Set, get, or remove component specific property key value pairs, used for guarding multiple installations or for inter-component communication.|
|[`ensure_ram_size`](linux/ensure_ram_size)|Check RAM (and SWAP) size and fail if the total RAM (/SWAP) size is less than specified. The unit size is `MiB`. |
|[`ensure_rm`](linux/ensure_rm)|Robustly remove files or directories.|
|[`ensure_sbom_format`](linux/ensure_sbom)|Format SBOM elements.|
|[`ensure_parse_device`](linux/ensure_parse)|Parse command line for device selection: `--gpu`, `--npu`, or `--cpu`. |
|[`ensure_skills`](linux/ensure_skills)|Add/remove skill files.|
|[`ensure_sudo`](linux/ensure_sudo)|Robustly invoke `sudo`. The proxy settings of the current user are passed along with the sudo command.|
|[`ensure_tmpdir`](linux/ensure_tmpdir)|Robustly create and destroy a temporary directory.|
|[`ensure_trap`](linux/ensure_trap)|Set/reset trap commands. Support nested trap.|

### Debian Functions

| Function Name |  Description |
|:--------------|:-------------|
|[`ensure_apt`](debian/ensure_apt)|Invoke `apt` with additional checks, for example, ensuring `update` execute only once and removing non-exist components from `remove|autoremove|purge|autopurge`. |
|[`ensure_apt_is_installed`](debian/ensure_apt)|Check if a list of `apt` packages is installed.|
|[`ensure_apt_allow_downgrades`](debian/ensure_apt)|Check if the degraded components of an installation command is within an expected list.|
|[`ensure_apt_key`](debian/ensure_apt_key)|Download and add a trusted key to the apt key ring.|
|[`ensure_apt_install_package`](debian/ensure_apt_package)<br>[`ensure_apt_remove_package`](debian/ensure_apt_package)|Glue functions for installing/removing apt packages.|
|[`ensure_apt_preference`](debian/ensure_apt_preference)|Create an apt preference file.|
|[`ensure_apt_source`](debian/ensure_apt_source)<br>[`ensure_apt_source_remove`](debian/ensure_apt_source)|Create/remove an apt source file.|
|[`ensure_grub_set_default_entry`](debian/ensure_grub)|Set the default boot entry.|
|[`ensure_grub_set_kernel_args`](debian/ensure_grub)|Set kernel arguments.|

### Fedora Functions

| Function Name |  Description |
|:--------------|:-------------|
|[`ensure_dnf`](fedora/ensure_dnf)|Invoke `dnf` with additional checks.|
|[`ensure_dnf_is_installed`](fedora/ensure_dnf)|Check if a list of `dnf` packages is installed.|
|[`ensure_dnf_enable_epel`](fedora/ensure_dnf)|Enable the `epel` repository.|
|[`ensure_dnf_install_package`](fedora/ensure_dnf_package)<br>[`ensure_dnf_remove_package`](fedora/ensure_dnf_package)|Glue functions for installing/removing dnf packages.|


### Windows OS Common Functions

| Function Name | Description |
|:--------------|:------------|
|[`EnsureColumns`](windows/ensure_columns.ps1)|Format piped objects as a table; pass strings through unchanged.|
|[`EnsureDiskSpace`](windows/ensure_disk_space.ps1)|Check free space on a drive against a minimum in GiB.|
|[`EnsureGitClone`](windows/ensure_git.ps1)|Clone a repository, optionally at a branch, unless the destination exists.|
|[`EnsureHfToken`](windows/ensure_hf_token.ps1)|Use `HF_TOKEN` or prompt for it securely.|
|[`EnsureIp`](windows/ensure_ip.ps1)|Return non-loopback, non-link-local IPv4 addresses.|
|[`EnsureParseModuleOptions`, `EnsureParseOption`, `EnsureParseValueOption`, `EnsureParseReinstall`](windows/ensure_parse.ps1)|Get global options, the module list, `--`, and another module's options; parse flags and values.|
|[`EnsureParseDevice`](windows/ensure_parse.ps1)|List video controllers, optionally filtered by name pattern.|
|[`EnsurePortsOpen`](windows/ensure_ports_open.ps1)|Check that the specified TCP ports have listeners.|
|[`EnsureProjectPath`](windows/ensure_project_path.ps1)|Return the installer state directory, creating it if needed.|
|[`EnsureProp`](windows/ensure_prop.ps1)|Get, set, or remove a property in the installer state directory.|
|[`EnsureRamSize`](windows/ensure_ram_size.ps1)|Check total physical RAM against a minimum in GiB.|
|[`EnsureSbomFormat`](windows/cli_utils.ps1)|Format supported SBOM keys and values.|
|[`EnsureSudo`](windows/ensure_sudo.ps1)|Check administrator status or run a command with elevation.|
|[`EnsureTmpdir`](windows/ensure_tmpdir.ps1)|Create or remove a temporary directory with restricted access.|
|[`EnsureTrap`](windows/ensure_trap.ps1)|Register temporary-path cleanup when PowerShell exits.|
|[`EnsureWinget`](windows/ensure_winget.ps1)|Run Winget with `-ArgumentList` and optional `-Elevated`; return `ExitCode` and `Output`. Refresh the process PATH before execution and afterward, including failures, so subsequent verification and components can find installed tools.|
|[`EnsureWingetRefreshPath`](windows/ensure_winget.ps1)|Merge saved machine/user PATH entries into the current process, preserving session-only entries and precedence. Deduplicate entries without modifying persistent environment settings.|






