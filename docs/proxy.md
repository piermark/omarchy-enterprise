# Proxy

Omarchy (Hyprland) has no desktop proxy setting: Chrome, Chromium, `pacman`, curl, Python and most
command-line tools read the `http_proxy`, `https_proxy` and `no_proxy` variables. Omarchy Enterprise
sets them once for every account, local and domain. Tested on Omarchy 4.6.

## From the Control Center

**Control Center → Proxy**: host, port and exceptions, then **Apply proxy** (administrator
authorization). The new values apply from the **next sign-in**; open sessions keep their settings.
**Turn off the proxy** removes everything.

Exceptions are reached directly, never through the proxy. The page suggests:

- `localhost`, `127.0.0.1`, `::1` (always kept: the Windows VM and local services);
- the Active Directory domain, for example `.example.com`;
- the private networks `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`.

Keep the domain and the internal networks: the Active Directory tools reach the Windows servers over
HTTP (WinRM, port 5985) and must not go through the proxy. Kerberos, LDAP, SMB and Remote Desktop do not
use the proxy.

## From the command line

```
sudo omarchy-enterprise services-apply proxy enable --host proxy.example.com --port 3128 \
    --exception .example.com --exception 10.0.0.0/8 --exception 172.16.0.0/12
omarchy-enterprise services-apply proxy status
sudo omarchy-enterprise services-apply proxy disable
```

## What it changes

| File | Content |
| --- | --- |
| `/etc/environment` | A marked block (`# BEGIN omarchy-enterprise proxy` … `# END`) with `http_proxy`, `https_proxy`, `no_proxy` and their upper-case forms; pam_env loads it at every sign-in (login screen, SSH, `su`). |
| `/etc/sudoers.d/50-omarchy-enterprise-proxy` | `env_keep` for those variables, so `sudo pacman` uses the proxy. Checked with `visudo -c`; if the check fails, both files are put back. |

Every write keeps a timestamped backup next to the file. If `/etc/environment` already sets one of
these variables by hand, nothing is changed: remove those lines first. Enterprise Guard watches both
files.

## Limits

- No proxy user name or password: they would be readable by every process of every account.
- Docker (pulling images, for example the Windows VM) has its own setting:
  `/etc/systemd/system/docker.service.d/http-proxy.conf` with `Environment="HTTP_PROXY=…"`
  `"HTTPS_PROXY=…"` `"NO_PROXY=…"`, then `systemctl daemon-reload && systemctl restart docker`.
- Applications with their own proxy setting (for example Firefox or Thunderbird configured by hand)
  follow it; by default they use the system variables.

## Check

After signing in again:

```
env | grep -i _proxy
curl -sI https://archlinux.org | head -1
sudo pacman -Sy
```
