# Proxy

Omarchy (Hyprland) non ha un'impostazione del proxy nel desktop: Chrome, Chromium, `pacman`, curl, Python
e la maggior parte degli strumenti da riga di comando leggono le variabili `http_proxy`, `https_proxy` e
`no_proxy`. Omarchy Enterprise le imposta una volta per tutti gli account, locali e di dominio. Provato su
Omarchy 4.6.

## Dal Control Center

**Control Center → Proxy**: host, porta ed eccezioni, poi **Applica il proxy** (serve l'autorizzazione di
un amministratore). I nuovi valori valgono dal **prossimo accesso**; le sessioni aperte mantengono le
impostazioni attuali. **Disattiva il proxy** toglie tutto.

Le eccezioni si raggiungono direttamente, mai attraverso il proxy. La pagina propone:

- `localhost`, `127.0.0.1`, `::1` (sempre presenti: VM Windows e servizi locali);
- il dominio Active Directory, per esempio `.example.com`;
- le reti private `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`.

Lascia il dominio e le reti interne: gli strumenti di Active Directory raggiungono i server Windows in HTTP
(WinRM, porta 5985) e non devono passare dal proxy. Kerberos, LDAP, SMB e Desktop remoto non usano il proxy.

## Da riga di comando

```
sudo omarchy-enterprise services-apply proxy enable --host proxy.example.com --port 3128 \
    --exception .example.com --exception 10.0.0.0/8 --exception 172.16.0.0/12
omarchy-enterprise services-apply proxy status
sudo omarchy-enterprise services-apply proxy disable
```

## Cosa modifica

| File | Contenuto |
| --- | --- |
| `/etc/environment` | Un blocco marcato (`# BEGIN omarchy-enterprise proxy` … `# END`) con `http_proxy`, `https_proxy`, `no_proxy` e le forme maiuscole; pam_env lo carica a ogni accesso (schermata di login, SSH, `su`). |
| `/etc/sudoers.d/50-omarchy-enterprise-proxy` | `env_keep` per quelle variabili, così `sudo pacman` usa il proxy. Controllato con `visudo -c`; se il controllo fallisce, entrambi i file tornano come prima. |

Ogni scrittura conserva una copia con data accanto al file. Se `/etc/environment` imposta già a mano una di
queste variabili, non viene cambiato nulla: togli prima quelle righe. Enterprise Guard sorveglia entrambi i file.

## Limiti

- Niente nome utente o password del proxy: sarebbero leggibili da ogni processo di ogni account.
- Docker (scaricare immagini, per esempio la VM Windows) ha un'impostazione sua:
  `/etc/systemd/system/docker.service.d/http-proxy.conf` con `Environment="HTTP_PROXY=…"`
  `"HTTPS_PROXY=…"` `"NO_PROXY=…"`, poi `systemctl daemon-reload && systemctl restart docker`.
- Le applicazioni con un proxy impostato a mano (per esempio Firefox o Thunderbird) seguono il loro;
  di norma usano le variabili di sistema.

## Verifica

Dopo un nuovo accesso:

```
env | grep -i _proxy
curl -sI https://archlinux.org | head -1
sudo pacman -Sy
```
