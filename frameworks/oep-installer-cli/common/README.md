
### Introduction

This directory contains shared helpers for OEP installer components. Refer to the linked implementations for details.

### Linux

| Helpers | Purpose |
|:--------|:--------|
| [`ensure_agent_configured`](linux/ensure_agent) | Check agent installation. |
| [`ensure_service_close_fds`](linux/ensure_service) | Close inherited descriptors above standard input, output, and error in the current process. |
| [`ensure_disk_size`](linux/ensure_disk_size), [`ensure_ram_size`](linux/ensure_ram_size) | Check system resources. |
| [`ensure_fetch`](linux/ensure_fetch), [`ensure_git`](linux/ensure_git) | Download files and clone repositories. |
| [`ensure_group_add`](linux/ensure_group_add), [`ensure_sudo`](linux/ensure_sudo) | Manage groups and elevated commands. |
| [`ensure_hf_token`](linux/ensure_hf_token) | Obtain a Hugging Face token. |
| [`ensure_ip`](linux/ensure_ip), [`ensure_container_namespace`](linux/ensure_container) | Inspect network addresses and check container resources and ports. |
| [`ensure_parse_module_options`, `ensure_parse_option`, `ensure_parse_value_option`, `ensure_parse_device`](linux/ensure_parse) | Parse component arguments. |
| [`ensure_project_path`](linux/ensure_project_path), [`ensure_prop`](linux/ensure_prop) | Manage component paths and properties. |
| [`ensure_rm`](linux/ensure_rm), [`ensure_tmpdir`](linux/ensure_tmpdir), [`ensure_trap`](linux/ensure_trap) | Manage temporary files and cleanup. |
| [`ensure_sbom_format`](linux/ensure_sbom), [`ensure_skills`](linux/ensure_skills) | Format SBOM data and manage skills. |

### Debian

| Helpers | Purpose |
|:--------|:--------|
| [`ensure_apt`, `ensure_apt_is_installed`, `ensure_apt_allow_downgrades`](debian/ensure_apt), [`ensure_apt_install_package`, `ensure_apt_remove_package`](debian/ensure_apt_package) | Manage packages. |
| [`ensure_apt_key`](debian/ensure_apt_key), [`ensure_apt_preference`](debian/ensure_apt_preference), [`ensure_apt_source`, `ensure_apt_source_remove`](debian/ensure_apt_source) | Manage package sources and preferences. |
| [`ensure_grub_set_default_entry`, `ensure_grub_set_kernel_args`](debian/ensure_grub) | Configure GRUB. |

### Fedora

| Helpers | Purpose |
|:--------|:--------|
| [`ensure_dnf`, `ensure_dnf_is_installed`](fedora/ensure_dnf), [`ensure_dnf_install_package`, `ensure_dnf_remove_package`](fedora/ensure_dnf_package) | Manage packages and check installed versions. |
| [`ensure_dnf_enable_epel`](fedora/ensure_dnf) | Enable the EPEL repository. |

### Windows

| Helpers | Purpose |
|:--------|:--------|
| [`EnsureColumns`](windows/ensure_columns.ps1), [`EnsureSbomFormat`](windows/cli_utils.ps1) | Format output and SBOM data. |
| [`EnsureDiskSpace`](windows/ensure_disk_space.ps1), [`EnsureRamSize`](windows/ensure_ram_size.ps1) | Check system resources. |
| [`EnsureGitClone`](windows/ensure_git.ps1), [`EnsureHfToken`](windows/ensure_hf_token.ps1) | Clone repositories and obtain a Hugging Face token. |
| [`EnsureIp`](windows/ensure_ip.ps1), [`EnsureContainerNamespace`](windows/ensure_container.ps1) | Inspect network addresses and check ports for conflicts. |
| [`EnsureParseModuleOptions`, `EnsureParseOption`, `EnsureParseValueOption`, `EnsureParseReinstall`, `EnsureParseDevice`](windows/ensure_parse.ps1) | Parse arguments and select devices. |
| [`EnsureProjectPath`](windows/ensure_project_path.ps1), [`EnsureProp`](windows/ensure_prop.ps1) | Manage component paths and properties. |
| [`EnsureSudo`](windows/ensure_sudo.ps1) | Run commands with elevation. |
| [`EnsureTmpdir`](windows/ensure_tmpdir.ps1), [`EnsureTrap`](windows/ensure_trap.ps1) | Manage temporary files and cleanup. |
| [`EnsureWinget`, `EnsureWingetGetInstalledScope`, `EnsureWingetRefreshPath`](windows/ensure_winget.ps1) | Run Winget and manage its installation scope and PATH. |

`EnsureContainerNamespace -Operation start -Name my_component -Resources @('port:80', 'port:443')` records resources and stops known conflicting modules before rechecking the ports. Windows currently supports only `port:` resources.




