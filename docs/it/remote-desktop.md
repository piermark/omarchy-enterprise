# Desktop remoto (Omarchy Enterprise 1.0.0)

Collegati da Windows con **Connessione Desktop remoto (mstsc)** a una postazione Omarchy unita ad
Active Directory ed entra con l'account di dominio, come su un PC Windows.

- TLS e **NLA obbligatori**; autenticazione **solo Kerberos** con l'**account computer** della
  postazione (nessun account di servizio, nessuna password salvata).
- Autorizzazione per **gruppi AD** tramite SSSD; con `--sssd-gpo` vale anche la GPO
  *Consenti accesso tramite Servizi Desktop remoto*.
- **Postazione** (come Windows 11 Pro) o **multisessione** (come Windows Server RDS, un desktop
  Hyprland per ogni utente). **Una sessione per utente**: chi è già collegato ritrova la sua sessione.
- **Privacy della console**: mentre usi in remoto la sessione della postazione, il monitor è spento e
  tastiera e mouse locali sono disattivati; alla disconnessione la sessione si blocca.
- **Timeout**: disconnessione dopo un periodo senza input (`idle_timeout_minutes`) e chiusura dei
  desktop remoti disconnessi (`disconnected_timeout_minutes`).

> Versione di laboratorio, provata dal vivo con mstsc di Windows 10 su un dominio AD reale.
> Prima dell'uso in produzione serve una revisione di sicurezza indipendente.

## Installazione

```sh
sudo pacman -U omarchy-enterprise-rdp-1.0.0-1-x86_64.pkg.tar.zst
sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo
```

Prima, sulla postazione unita al dominio: nome DNS registrato (`net ads dns register -P`) e SPN
TERMSRV nel keytab:

```sh
sudo net ads setspn add TERMSRV/ws01.example.com -P
sudo net ads setspn add TERMSRV/WS01 -P
sudo net ads keytab create -P
```

Se sulla postazione c'è anche la VM Windows (pubblica `127.0.0.1:3389`), fai ascoltare il servizio
solo sull'indirizzo della LAN: `oe-rdp-setup --bind 192.0.2.10:3389`, oppure `OE_RDP_BIND` in
`/etc/oe-rdp/oe-rdp.env` e `systemctl restart oe-rdp`. Il valore predefinito `0.0.0.0:3389` occupa anche
`127.0.0.1:3389`: la VM non parte e il Centro di controllo segnala il conflitto.

Poi apri la porta 3389 solo verso le reti dei client e gestisci tutto dal **Centro di controllo →
Desktop remoto** (modalità, gruppi, limiti, timeout, sessioni).

## Collegarsi

Da Windows: `mstsc /v:ws01.example.com` (usa il **nome**, non l'indirizzo IP: per IP Windows passa a
NTLM, che il servizio rifiuta). Utente `EXAMPLE\utente`.

## Sessioni

```sh
sudo oe-rdp-sessions list
sudo oe-rdp-sessions disconnect utente@example.com   # il desktop resta attivo
sudo oe-rdp-sessions close utente@example.com        # chiude un desktop remoto
```

## Aggiornamenti di Omarchy

La modalità postazione non dipende dalle versioni di Hyprland. I desktop remoti della multisessione
usano una libreria aquamarine con una piccola patch, da ricompilare quando Arch aggiorna aquamarine:

```sh
oe-rdp-compat pending        # prima: aggiornamenti in attesa che riguardano il Desktop remoto
oe-rdp-compat check          # dopo: la patch è ancora compatibile?
sudo oe-rdp-compat rebuild   # se no: scarica il sorgente ufficiale, applica la patch, compila, installa
```

Un hook di pacman esegue il controllo dopo ogni aggiornamento di Hyprland o aquamarine; nel
Centro di controllo la stessa funzione è in **Aggiornamenti e recupero → Compatibilità del Desktop
remoto**. Gli snapshot automatici di Omarchy permettono di avviare il sistema precedente.

## Problemi frequenti

| Sintomo | Causa |
|---|---|
| mstsc: "errore di autenticazione … oplock …" | testo di mstsc per un errore NLA: leggi `journalctl -u oe-rdp` |
| rifiuto collegandosi per IP | usa il nome della postazione (Kerberos) |
| `remote session failed to start … 224 (PAM …)` | SSSD nega il servizio `oe-rdp`: `oe-rdp-setup --sssd-gpo` oppure la GPO dei Servizi Desktop remoto |
| `account is not the owner of the Hyprland session` | modalità postazione: entra solo l'utente collegato alla postazione |
| `no RDP agent is running` | l'utente non ha una sessione grafica aperta o l'agente è fermo |
| monitor spento dopo la disconnessione | il monitor non accetta la riaccensione DDC/CI: premi il tasto; la sessione è comunque bloccata |

Guida completa in inglese: [Remote Desktop](../remote-desktop.md).
