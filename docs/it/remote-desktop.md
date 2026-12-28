# Desktop remoto (Omarchy Enterprise 1.2.0)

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
- **Risoluzione della sessione di postazione**: collegandoti alla sessione aperta sullo schermo vedi il
  desktop alla risoluzione di mstsc (schermo virtuale; i monitor fisici si spengono e tornano come erano
  alla fine). Con `seat_resolution = "monitor"` resta la risoluzione del monitor fisico.
- **Timeout**: disconnessione dopo un periodo senza input (`idle_timeout_minutes`) e chiusura dei
  desktop remoti disconnessi (`disconnected_timeout_minutes`).

> Versione di laboratorio, provata dal vivo con mstsc di Windows 10 su un dominio AD reale.
> Prima dell'uso in produzione serve una revisione di sicurezza indipendente.

## Installazione

```sh
sudo pacman -U omarchy-enterprise-rdp-1.3.0-1-x86_64.pkg.tar.zst
sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo
```

### L'opzione *Desktop remoto in entrata (RDP)*

È attiva quando `omarchy-enterprise-rdp` è installato. Centro di controllo → **Desktop remoto**, passo *Desktop remoto*
di **Configura questo PC**, `./install.sh --bootstrap … --rdp-package ARCHIVIO`, oppure:

```sh
sudo omarchy-enterprise services-apply incoming-rdp enable --package omarchy-enterprise-rdp-1.3.0-1-x86_64.pkg.tar.zst
sudo omarchy-enterprise services-apply incoming-rdp disable
```

- **Attiva** (già installato): non viene toccato niente, e *Configura questo PC* lascia le impostazioni di `/etc/oe-rdp`.
- **Disattivarla** rimuove il pacchetto: **le connessioni Desktop remoto verso questo PC smettono di funzionare**. La VM
  Windows e le sue app continuano a funzionare, e `hyprland`, `aquamarine` e `hyprutils` non bloccano più gli
  aggiornamenti pianificati. Restano le impostazioni e le regole del firewall, per quando la riattiverai. Viene rifiutata
  se una sessione Desktop remoto è aperta o scollegata: chiudila prima, e disattiva l'opzione stando davanti al PC.
- **Riattivarla** installa il pacchetto e avvia il servizio con le impostazioni di prima. La prima volta serve ancora
  `oe-rdp-setup` (lo esegue *Configura questo PC*). Senza `--package` si usa un repository pacman configurato.

Prima, sulla postazione unita al dominio: nome DNS registrato (`net ads dns register -P`) e SPN
TERMSRV nel keytab:

```sh
sudo net ads setspn add TERMSRV/ws01.example.com -P
sudo net ads setspn add TERMSRV/WS01 -P
sudo net ads keytab create -P
```

`oe-rdp-setup` mette il servizio in ascolto sull'indirizzo LAN della postazione (quello a cui risolve il
suo nome DNS, altrimenti quello della rotta predefinita) e, se rieseguito, mantiene l'indirizzo già
configurato. Per cambiarlo: `oe-rdp-setup --bind 192.0.2.10:3389`, oppure `OE_RDP_BIND` in
`/etc/oe-rdp/oe-rdp.env` e `systemctl restart oe-rdp`. Con un indirizzo DHCP, rieseguilo se l'indirizzo
cambia. Evita `0.0.0.0:3389` se sulla postazione c'è la VM Windows: occupa anche `127.0.0.1:3389`, la VM
non parte e il Centro di controllo segnala il conflitto.

Poi apri la porta 3389 solo verso le reti dei client e gestisci tutto dal **Centro di controllo →
Desktop remoto** (modalità, gruppi, limiti, timeout, sessioni).

## Collegarsi

Da Windows: `mstsc /v:ws01.example.com`, utente `EXAMPLE\utente`. Per **nome** Windows usa Kerberos.
Per **indirizzo IP** (`mstsc /v:192.0.2.10`) Windows non può usare Kerberos e manda NTLMv2: il servizio
lo fa verificare a un controller di dominio tramite winbind, come un membro di dominio Windows, senza
mai vedere la password. NTLMv1 non è mai accettato. Per consentire solo le connessioni per nome:
`allow_ip_logon = false` (Control Center: *Consenti connessioni per indirizzo IP*).

Il suono esce dal PC client (*Riproduci in questo computer*) e i file si copiano e incollano nei due
sensi tramite gli appunti.

**Unità.** In mstsc, *Risorse locali → Altro… → Unità*: le unità scelte compaiono su Omarchy in
`~/tsclient/<lettera>` (per esempio `~/tsclient/C`) per tutta la connessione. Per disattivarle a tutti:
`drive_redirection = false` (Control Center: *Unità del client*).

**Più monitor.** In mstsc, *Schermo → Usa tutti i monitor per la sessione remota*: ogni monitor del client
diventa un monitor in Hyprland, nella stessa posizione, con i suoi workspace. Viaggiano come una sola
immagine video di al massimo 3840×2160 in totale, che mstsc mostra come un solo monitor largo (come
`mstsc /span`): ogni schermo mostra la sua parte alla risoluzione piena. Due Full HD affiancati sì, due QHD no
(diventano un solo monitor anche in Hyprland). Un cambio dei monitor durante la connessione vale dalla connessione successiva. La sessione
mostrata sul monitor fisico (`seat_resolution = "monitor"`) resta su un monitor.

**Stampanti.** In mstsc, *Risorse locali → Stampanti*: ogni stampante del client diventa una coda di stampa su
Omarchy, con il nome della stampante e del computer client (per esempio `HP_LaserJet_PC01`), visibile solo
all'utente collegato; la stampante predefinita del client è la predefinita durante la connessione. Si stampa da
qualsiasi app di Omarchy e il lavoro va alla stampante installata su Windows. La coda usa un driver generico,
PostScript di default (`printer_format = "pcl"` o `"pdf"` per le stampanti che lo richiedono, Control Center:
*Formato di stampa*), quindi la stampante deve capire quel linguaggio: quasi tutte le stampanti da ufficio
accettano PostScript o PCL. I lavori PostScript e PDF iniziano con il comando PJL che porta la stampante in quel
linguaggio, come fanno i driver di Windows: così le stampanti impostate sull'emulazione PCL li stampano invece di
mostrarne il testo. Il driver PCL generico stampa in bianco e nero; PostScript e PDF mantengono i colori. Le stampanti virtuali (Microsoft Print to PDF, XPS, OneNote, fax) sono escluse. Le
code spariscono quando l'utente si scollega. Servono `cups`, `cups-filters` e `ghostscript`. Per disattivarle:
`printer_redirection = false` (Control Center: *Stampanti del client*, o Criteri di gruppo). Le smart card del
client non sono disponibili.

**Microfono.** Con mstsc *Risorse locali → Impostazioni audio remoto → Registra da questo computer*, il microfono
del client diventa la sorgente *RDP client microphone* della sessione (PipeWire) finché si è collegati: le chiamate
nel browser (Teams, Meet…) e le altre app lo usano, ed è preferito ai microfoni del PC salvo che l'utente ne abbia
scelto un altro. PCM a 16 bit, circa 20 ms per pacchetto; nulla viene registrato o scritto nei log. Per disattivarlo:
`microphone_redirection = false` (Control Center: *Microfono del client*).

**Qualità.** 60 fotogrammi al secondo, 20 Mbit/s, qualità H.264 18, codifica sulla GPU: pensata per la LAN.

## Sessioni

```sh
sudo oe-rdp-sessions list
sudo oe-rdp-sessions disconnect utente@example.com   # il desktop resta attivo
sudo oe-rdp-sessions close utente@example.com        # chiude un desktop remoto
```

Chiudere mstsc con la X disconnette soltanto: un desktop remoto separato resta aperto (con le sue app) fino a
`disconnected_timeout_minutes` (Centro di controllo → Desktop remoto → Timeout disconnesse; 1 = chiuso circa un
minuto dopo la finestra, 0 = mai). Se nel frattempo lo stesso utente entra dalla schermata, il desktop remoto
viene chiuso prima, così il desktop locale può partire (per uno stesso account non possono essere aperti insieme).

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
| rifiuto collegandosi per IP | `allow_ip_logon = false`, oppure `logons by IP address disabled` all'avvio (manca `workgroup` in smb.conf) |
| `remote session failed to start … 224 (PAM …)` | SSSD nega il servizio `oe-rdp`: `oe-rdp-setup --sssd-gpo` oppure la GPO dei Servizi Desktop remoto |
| `account is not the owner of the Hyprland session` | modalità postazione: entra solo l'utente collegato alla postazione |
| `no RDP agent is running` | l'utente non ha una sessione grafica aperta o l'agente è fermo |
| lettere maiuscole/minuscole sbagliate | il Caps Lock segue il client: fa fede la spia del PC Windows. Dalla 1.3.0 vale anche per i caratteri inviati come Unicode (tastiera touch, app per macOS, iOS e Android). Cliccare un'altra finestra e tornare su quella remota riallinea i tasti di blocco |
| le nuove sessioni remote non partono su un PC con due GPU | `oe-rdp-render-node` mostra il nodo di rendering usato (la GPU dello schermo di avvio); `OE_RDP_RENDER_NODE` in un drop-in di `oe-rdp-session@.service` ne sceglie un altro |
| monitor spento dopo la disconnessione | il monitor non accetta la riaccensione DDC/CI: premi il tasto; la sessione è comunque bloccata |
| Hyprland: "you locked screen but the lockscreen app died" | la schermata di blocco di Omarchy si è chiusa con la sessione bloccata: `oe-rdp-lock-guard` la rimette entro circa 40 s (`journalctl --user -t oe-rdp-lock-guard`); a mano, da una console di testo come quell'utente: `omarchy-restart-shell` con l'Hyprland dello schermo |

Guida completa in inglese: [Remote Desktop](../remote-desktop.md).
