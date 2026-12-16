# VMware: Horizon e vSphere

Centro di controllo → **VMware**.

## Server

Scrivi i server di connessione Horizon e i server vCenter (`nome=host`, il nome è facoltativo, separati da virgole)
e premi **Salva i server** (autorizzazione di amministratore). Ogni server diventa una voce del menu di Omarchy per
tutti gli account del PC (`/usr/local/share/applications/omarchy-enterprise-vmware-*.desktop`, impostazioni in
`/etc/omarchy-enterprise/vmware.json`):

- **Horizon – nome**: apre il client Horizon su quel server (`horizon-client --serverURL=host`); compare solo se il
  client è installato.
- **vSphere – nome**: apre il vSphere Client (`https://host/ui`) come web app di Omarchy. Solo indirizzi https.

Riga di comando: `sudo omarchy-enterprise services-apply vmware set --horizon Ufficio=horizon.example.com --vsphere vcenter.example.com`.

## Client

Omarchy Enterprise non li include (licenza dei produttori):

- **Omnissa Horizon Client**: **Installa** apre un terminale che esegue `omarchy-pkg-aur-add omnissa-horizon-client`,
  come Omarchy installa i programmi AUR: il pacchetto si costruisce dal download di Omnissa e pacman chiede la tua
  password. AUR è un archivio della comunità: il pacchetto non è ufficiale.
- **VMware Remote Console** (VMRC, la console delle macchine virtuali dal vSphere Client): scarica il file Linux
  `VMware-Remote-Console-<versione>.<build>.x86_64.bundle` dal portale di supporto Broadcom (12.x per chiunque abbia
  un account; 13.x con contratto vSphere Foundation o VMware Cloud Foundation), confronta il suo SHA-256 con quello
  mostrato dal portale (`sha256sum FILE`), poi **Installa da file…**. Il programma di installazione gira come
  amministratore da una copia privata del file, con la licenza accettata (`--console --required --eulas-agreed`).
  Un file modificabile da altri utenti (per esempio lasciato in `/tmp`) viene rifiutato: tienilo in una tua cartella.
  Arch non ha `/etc/init.d`, che il programma di installazione richiede: ne viene creata una vuota prima.

Il vSphere Client non richiede nulla: funziona nel browser, e così la sua *Web Console*.

## Non ancora verificato

Accesso singolo con il ticket Kerberos della sessione (Horizon potrebbe chiedere la password di dominio), Horizon e
VMRC su Hyprland (tramite XWayland), i link `vmrc://` del vSphere Client.
