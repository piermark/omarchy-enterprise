# Lanciatore della VM Windows

`omarchy-enterprise-windows` apre una macchina virtuale Windows che gira in un container Docker
([dockur/windows](https://github.com/dockur/windows)) con la porta RDP pubblicata su localhost.

- Se la VM è spenta, il lanciatore la avvia (`omarchy-enterprise-windows-start.service`) e attende che sia pronta.
  La unit resta attiva finché Windows è acceso: allo spegnimento o al riavvio della postazione Windows riceve
  uno spegnimento ordinato e ha fino a 120 s per chiudersi prima che Docker si fermi.
  Una regola polkit consente a **ogni utente seduto alla postazione** (locale o di dominio) di avviare o
  spegnere quella VM; non concede altro (nessun gruppo docker, nessun'altra unit).
- Gli **utenti di dominio** entrano nella VM con **lo stesso account** usato su Omarchy (`utente@dominio`, per qualsiasi
  dominio; con `DOMAIN_NETBIOS` diventa `NETBIOS\utente`), come su un PC Windows nel dominio; la VM deve essere
  unita al dominio (`DOMAIN_LOGIN=yes`, predefinito).
- La prima volta ogni utente inserisce la password (gli utenti locali anche l'account Windows; viene proposto il
  nome utente Linux).
  La password resta nel portachiavi dell'utente (libsecret) e non passa mai sulla riga di comando.
- Gli errori sono segnalati con notifiche.

## Configurazione

```sh
sudo install -Dm644 /usr/share/omarchy-enterprise/windows-vm.conf.example /etc/omarchy-enterprise/windows-vm.conf
sudoedit /etc/omarchy-enterprise/windows-vm.conf     # nome del container, impronta del certificato
```

Tieni la porta RDP della VM legata a `127.0.0.1`. Imposta `CERT_FINGERPRINT` con l'impronta SHA-256 del
certificato RDP della VM; se è vuota FreeRDP si fida del certificato al primo uso.

### Utenti di dominio che non sono amministratori

Windows fa entrare in Desktop remoto solo gli amministratori e i membri del gruppo locale *Utenti
desktop remoto*. Per tutti gli utenti di dominio di questo PC, esegui una volta nella VM, in
PowerShell come amministratore (il SID vale per qualsiasi lingua di Windows):

```powershell
Add-LocalGroupMember -SID S-1-5-32-555 -Member "EXAMPLE\Domain Users"
Get-LocalGroupMember -SID S-1-5-32-555
```

La VM ascolta solo su `127.0.0.1`: la raggiungono gli utenti che hanno fatto l'accesso a questo PC, non la rete.

## Uso

| Comando | Effetto |
|---|---|
| `omarchy-enterprise-windows` (voce di menu **Windows**) | avvia la VM se serve e si collega |
| `omarchy-enterprise-windows --stop` | spegne la VM |
| `omarchy-enterprise-windows --forget-password` | dimentica account e password Windows di questo utente |

Windows 11 consente una sola sessione remota interattiva: se si collega un secondo utente, il primo viene scollegato.


## App Windows su Omarchy (RemoteApp)

I programmi installati nella VM (Office, un gestionale, qualsiasi programma con un .exe) possono aprirsi come
finestre proprie su Omarchy, con un'icona nel menu, senza mostrare il desktop di Windows e senza installare
nulla su Omarchy. La VM parte da sola in background quando apri un'app.

1. **Una volta sola, nella VM** (Windows 10/11 Pro o Enterprise): Prompt dei comandi come amministratore:

   ```
   reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Terminal Server\TSAppAllowList" /v fDisabledAllowList /t REG_DWORD /d 1 /f
   reg add "HKLM\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services" /v fAllowUnlistedRemotePrograms /t REG_DWORD /d 1 /f
   ```
2. **Centro di controllo → VM Windows → App Windows su Omarchy**: *Trova le app installate nella VM* (il
   PowerShell nascosto della connessione delle app elenca i programmi del menu Start della VM, con le loro icone;
   le app aperte restano aperte), oppure scegli uno comune (Word, Excel,
   PowerPoint, Outlook…), oppure scrivi il percorso di qualsiasi programma; **Aggiungi al menu**.
3. Apri l'app dal menu di Omarchy come tutte le altre.

Riga di comando: `omarchy-enterprise winapp list | add NOME PERCORSO | remove ID | run ID | presets | scan`.

Note: un'app si apre solo se non c'è un desktop Windows completo aperto con lo stesso account (chiudi prima
la finestra di Windows). Ogni utente ha il proprio elenco (~/.config/omarchy-enterprise/windows-apps.json).
Windows riceve lo stesso account e la stessa password dell'icona Windows.
Più app (anche più copie della stessa) possono essere aperte insieme: condividono una connessione e una
sessione Windows; un piccolo PowerShell nascosto nella VM avvia ogni programma che apri. Dopo la chiusura dell'ultima app la sessione Windows resta pronta per 2 minuti, così un'app riaperta subito parte senza attesa; poi viene chiusa. Le
finestre delle app hanno la barra del titolo e i pulsanti di Omarchy come ogni altra app e seguono tutte le modalità di finestra di
Omarchy (affiancate, scorrimento, flottanti, tutto schermo, workspace); dentro resta l'intestazione dell'app Windows.
Un'app appena aperta entra nella disposizione affiancata (le sue finestre di dialogo restano flottanti); Super+T la rende flottante.
La finestra Windows segue la dimensione data da Omarchy (affiancata, flottante, ridimensionata) se tutti i monitor hanno scala 1.
Problema noto (1.2.0): dopo aver spostato la finestra di Edge, una parte può apparire tagliata; chiudere e
riaprire Edge la mostra di nuovo intera.
