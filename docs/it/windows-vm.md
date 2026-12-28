# Lanciatore della VM Windows

`omarchy-enterprise-windows` apre una macchina virtuale Windows che gira in un container Docker
([dockur/windows](https://github.com/dockur/windows)) con la porta RDP pubblicata su localhost.

- Se la VM è spenta, il lanciatore la avvia (`omarchy-enterprise-windows-start.service`) e attende che sia pronta.
  La unit resta attiva finché Windows è acceso: allo spegnimento o al riavvio della postazione Windows riceve
  uno spegnimento ordinato e ha fino a 120 s per chiudersi prima che Docker si fermi.
  Una regola polkit consente a **ogni utente seduto alla postazione** (locale o di dominio) di avviare o
  spegnere quella VM; non concede altro (nessun gruppo docker, nessun'altra unit). In una sessione di Desktop remoto
  l'utente non è seduto alla postazione: avviare, riprendere o spegnere la VM chiede una password di amministratore,
  in una finestra di quella sessione.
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
| `omarchy-enterprise-windows --pause` | sospende subito la VM in esecuzione (`docker pause`) |
| `omarchy-enterprise-windows --resume` | riprende una VM sospesa |
| `omarchy-enterprise-windows --status` | mostra stato della VM e sospensione automatica |
| `omarchy-enterprise-windows --forget-password` | dimentica account e password Windows di questo utente |
| `omarchy-enterprise-windows --prestart` | avvia la VM in background (eseguito all'accesso, vedi sotto) |

Windows 11 consente una sola sessione remota interattiva: se si collega un secondo utente, il primo viene scollegato.


## App Windows su Omarchy (RemoteApp)

I programmi installati nella VM (Office, un gestionale, qualsiasi programma con un .exe) possono aprirsi come
finestre proprie su Omarchy, con un'icona nel menu, senza mostrare il desktop di Windows e senza installare
nulla su Omarchy. La VM parte da sola in background quando apri un'app.

1. **Una volta sola, nella VM** (Windows 10/11 Pro o Enterprise): Prompt dei comandi come amministratore:

   ```
   reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Terminal Server\TSAppAllowList" /v fDisabledAllowList /t REG_DWORD /d 1 /f
   reg add "HKLM\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services" /v fAllowUnlistedRemotePrograms /t REG_DWORD /d 1 /f
   schtasks /Create /TN "OmarchyEnterprise-TimeSync" /SC MINUTE /MO 1 /RU SYSTEM /TR "w32tm /resync /nowait" /F
   ```

   La terza riga tiene giusto l'orologio di Windows quando la VM riprende dalla sospensione (vedi sotto); gli
   accessi di dominio falliscono con un orologio sbagliato di oltre 5 minuti.
2. **Centro di controllo → VM Windows → App Windows su Omarchy**: *Trova le app installate nella VM* (il
   PowerShell nascosto della connessione delle app elenca i programmi del menu Start della VM, con le loro icone;
   le app aperte restano aperte), oppure scegli uno comune (Word, Excel,
   PowerPoint, Outlook…), oppure scrivi il percorso di qualsiasi programma; **Aggiungi al menu**.
3. Apri l'app dal menu di Omarchy come tutte le altre.

Riga di comando: `omarchy-enterprise winapp list | add NOME PERCORSO | remove ID | run ID [FILE] | presets | scan | doctor`.

Note: un'app si apre solo se non c'è un desktop Windows completo aperto con lo stesso account (chiudi prima
la finestra di Windows). Ogni utente ha il proprio elenco (~/.config/omarchy-enterprise/windows-apps.json).
Windows riceve lo stesso account e la stessa password dell'icona Windows.
Più app (anche più copie della stessa) possono essere aperte insieme: condividono una connessione e una
sessione Windows; un piccolo PowerShell nascosto nella VM avvia ogni programma che apri. Dopo la chiusura dell'ultima app la sessione Windows resta pronta per 2 minuti, così un'app riaperta subito parte senza attesa; poi viene chiusa. Le
finestre delle app hanno la barra del titolo e i pulsanti di Omarchy come ogni altra app e seguono tutte le modalità di finestra di
Omarchy (affiancate, scorrimento, flottanti, tutto schermo, workspace); dentro resta l'intestazione dell'app Windows.
Un'app appena aperta entra nella disposizione affiancata (le sue finestre di dialogo restano flottanti); Super+T la rende flottante.
La finestra Windows segue la dimensione e la posizione date da Omarchy (affiancata, flottante, ridimensionata, spostata
su un altro monitor), con uno o più monitor, anche di risoluzioni e scale diverse: Windows riceve tutti i monitor
(con due o più serve `xorg-xrandr`; `omarchy-enterprise winapp doctor` lo controlla).
Le app seguono il tema di Omarchy: chiare o scure come il tema, barre del titolo nel suo colore di sfondo, selezioni
nel suo colore di accento (impostati nell'account Windows a ogni connessione e quando il tema cambia; Windows disegna
comunque i propri controlli e caratteri). Edge e Chrome girano nella VM senza
accelerazione grafica (la VM non ha una vera scheda grafica): con l'accelerazione la loro immagine restava dove era la
finestra prima che Omarchy la spostasse o ridimensionasse. L'avviatore la disattiva nell'impostazione del browser
mentre il browser è chiuso e li avvia con `--disable-gpu`. Una finestra di dialogo o un menu che si apre in parte fuori
dai monitor viene spostato dentro il monitor più vicino.
Le finestre sono disegnate dal desktop di Windows nella loro posizione reale (`APP_GRAPHICS=classic`, il predefinito
in `windows-vm.conf`); `APP_GRAPHICS=gfx` usa le immagini per finestra di FreeRDP, che possono restare indietro quando
una finestra viene spostata, ridimensionata o affiancata.

La barra del titolo e il bordo di Windows vengono tolti dalle finestre delle app dove li disegna Windows
(`APP_TITLE_BARS=omarchy`, il predefinito): un'app affiancata non ha barra e una flottante ha quella di Omarchy, come le
app Linux (Super+W chiude). I programmi che disegnano da sé la barra (Edge, Chrome, Office, il nuovo Blocco note) la
tengono. `APP_TITLE_BARS=windows` in `windows-vm.conf` o in `~/.config/omarchy-enterprise-windows.conf` mantiene le
barre di Windows (per le finestre aperte dopo la connessione successiva).
Le finestre che in Windows non si possono ridimensionare (dialoghi come la configurazione di PuTTY) restano
flottanti alla loro misura, centrate, come i dialoghi a misura fissa delle app Linux; le finestre ridimensionabili si
affiancano. Un'app affiancata in uno spazio più piccolo della sua misura minima in Windows (sembrava tagliata) diventa
flottante a quella misura. Le finestre di servizio di Windows (input, shell, menu Start) vanno in uno spazio di lavoro
nascosto invece di diventare riquadri vuoti.
I menu di Windows 11 (per esempio *File* nel Blocco note) sono traslucidi e in RemoteApp apparivano come un rettangolo
grigio vuoto: a ogni connessione il PowerShell nascosto disattiva gli *Effetti di trasparenza* dell'account Windows
(Impostazioni → Personalizzazione → Colori; `EnableTransparency=0` nel suo registro), se sono attivi. Anche il desktop
Windows completo dello stesso account resta senza trasparenze.
Per lo stesso motivo le ombre sotto menu e suggerimenti e le animazioni di menu e suggerimenti (in RemoteApp riquadri
neri traslucidi sopra Edge e le altre app) vengono spente nello stesso account (Impostazioni avanzate di sistema →
Prestazioni → Effetti visivi). Le finestre a comparsa (menu, suggerimenti, anteprime dei link) restano dove e grandi
quanto le mette Windows.

### Sospensione, avvio all'accesso, riconnessione

- **Windows su richiesta** (1.3.0, suggerito da @jdeal1725-sys nella #4): Windows non si avvia mai a mano. Aprire un'app Windows, *Apri con Windows* o il
  desktop Windows avvia la VM se è spenta, o la riprende se è in pausa: una notifica dice "Avvio di Windows…" (o
  "Ripresa di Windows…") e l'app si apre appena Windows risponde al Desktop remoto (il lanciatore aspetta una vera
  risposta RDP, non solo la porta aperta: niente errori di connessione mentre Windows si avvia; dopo un minuto avvisa
  che Windows è lento e continua ad aspettare).
- **Pausa automatica** (attiva, 15 minuti): quando nessuna app Windows, desktop Windows o viewer noVNC di nessun
  utente di questo PC è collegato da `SUSPEND_AFTER_MINUTES`, la VM va in pausa (`docker pause`: memoria e programmi
  aperti restano, nessun uso di CPU) con una notifica; la prossima app la riprende subito. `AUTO_PAUSE=no` la
  disattiva (anche `SUSPEND_AFTER_MINUTES=0`, come nella 1.2).
- **Spegnimento automatico** (disattivato, 60 minuti): `AUTO_SHUTDOWN=yes` spegne Windows in modo pulito
  (`docker stop`: Windows riceve lo spegnimento ACPI e fino a `SHUTDOWN_TIMEOUT`, 300 s, per chiudersi) dopo
  `SHUTDOWN_AFTER_MINUTES` senza connessioni, contati dall'ultima connessione, anche mentre è in pausa. Mai con una
  connessione aperta (ricontrollato subito prima) e mai con Windows occupato: se il container usa più di
  `BUSY_CPU_PERCENT` (25%) di CPU per 30 s, di solito Windows Update, lo spegnimento è rimandato di 30 minuti e
  Windows resta acceso per finire gli aggiornamenti. Una VM in pausa viene ripresa per un minuto prima di questo
  controllo. La prossima app riavvia Windows.
- **Protezioni**: un controllo alla volta (lock), nulla nei primi 5 minuti dopo l'avvio o la ripresa di Windows
  (nessun ciclo avvio/pausa), connessioni non contabili (`ss` assente o in errore) = "in uso". Ogni decisione va nel
  registro: `journalctl -u omarchy-enterprise-windows-idle`.
- **Impostazioni**: Centro di controllo → VM Windows (*Pausa automatica*, *Minuti prima della pausa*, *Spegnimento
  automatico*, *Minuti prima dello spegnimento*) o riga di comando:

  | Comando | |
  |---|---|
  | `omarchy-enterprise vm status` | stato (in esecuzione, in pausa, spenta), timer, tempo di inattività |
  | `omarchy-enterprise vm idle on [--timeout 15]` / `off` / `timeout N` / `status` | pausa automatica |
  | `omarchy-enterprise vm shutdown on [--timeout 60]` / `off` / `timeout N` / `status` | spegnimento automatico |

  Le modifiche richiedono i diritti di amministratore (`sudo` chiede la password). Anche `omarchy-enterprise
  diagnostics` e `omarchy-enterprise winapp doctor` mostrano stato e timer.
- A mano: `omarchy-enterprise-windows --pause` / `--resume` / `--status`, o Centro di controllo → VM Windows.
  Un vero salvataggio su disco (libvirt *managedsave*) non è possibile: la VM gira in un container Docker.
- **Avvio all'accesso**: `PRESTART=apps` (predefinito) avvia la VM in background quando accede un utente che ha app
  della VM nel menu, così la prima app si apre subito; `all` per tutti, `no` mai.
- **Riconnessione**: dopo una breve interruzione di rete, una sospensione del PC o la ripresa della VM la connessione
  delle app si ricollega da sola (riconnessione automatica di FreeRDP, poi fino a 3 nuovi tentativi sulla stessa
  sessione Windows, dove le app sono ancora aperte).

### Classi di finestra, apertura dei file, HiDPI

- Ogni finestra di app ha una classe propria `oe-winapp-<id app>` (programmi non nel menu: `oe-winapp-<nome programma>`)
  sulla stessa connessione condivisa: il dock le raggruppa e le regole delle finestre distinguono Word da Excel.
  Il PowerShell nascosto scrive quale programma possiede ogni titolo di finestra; Omarchy imposta la classe.
- **Apri con**: le voci di menu accettano un file (`omarchy-enterprise winapp run ID FILE`, oppure *Apri con* nel
  gestore file per i tipi che il programma conosce: Word, Excel, PowerPoint, PDF…). La cartella home è condivisa
  con la sessione delle app come `\\tsclient\home`, quindi `~/Documenti/a.docx` si apre come
  `\\tsclient\home\Documenti\a.docx`. Solo file nella cartella home. Le app Wine ricevono il file come `Z:\…`.
- **HiDPI**: Windows disegna le app alla scala del monitor Omarchy attivo quando si apre la connessione delle app
  (`/scale-desktop`, qualsiasi percentuale, per esempio 125% o 150%); Windows ha una sola dimensione del testo per tutti i monitor.
- L'elenco dei programmi della VM si aggiorna da solo una volta per connessione delle app; il Centro di controllo
  mostra l'ultimo.
- **Ripiego**: senza XWayland o `xfreerdp3` l'icona Windows apre il desktop Windows con `sdl-freerdp3` (Wayland
  nativo); le finestre RemoteApp richiedono `xfreerdp3`.

### Diagnosi

`omarchy-enterprise winapp doctor` (anche **Diagnosi delle app Windows** nel Centro di controllo) controlla: VM
accesa, sospesa o spenta, porta RDP occupata da un altro servizio, client FreeRDP, account e presenza della password
nel portachiavi (mai mostrata), finestra del desktop Windows aperta (le app non possono aprirsi accanto), RemoteApp
non consentito nella VM, accesso rifiutato, sessione Windows rimasta da una connessione precedente, programmi non
partiti e app del menu non più presenti nella VM. Codice di uscita 1 se trova un problema.

## App Windows con Wine (senza VM)

I programmi che funzionano con Wine possono girare su Omarchy stesso: si aprono subito, usano poca memoria e la
VM resta spenta. Ogni app è installata in un prefisso Wine tutto suo (`~/.local/share/omarchy-enterprise/wine/<app>`).

Runtime Wine (Criteri di gruppo, *Runtime Wine per le nuove app*):

- **Sistema** (predefinito): il pacchetto `wine` del PC. Pacchetti Arch firmati, nessun download quando si
  installano o aprono le app. Un aggiornamento di `wine` può cambiare il comportamento di un'app (la versione usata
  all'installazione è registrata nell'elenco delle app).
- **umu-launcher**: ogni app tiene la versione di Proton con cui è stata installata, isolata dagli aggiornamenti.
  Scarica lo Steam Linux Runtime da `repo.steampowered.com` (una volta per utente, circa 1 GB con Proton); i firewall
  aziendali lo bloccano spesso come applicazione *Steam* (categoria *Game*): va consentito quell'host.

1. Un amministratore installa Wine una volta: `sudo pacman -S wine wine-mono wine-gecko winetricks` (per umu-launcher:
   `sudo pacman -S umu-launcher`, multilib; quando richiesto scegli il driver Vulkan a 32 bit della GPU del PC).
2. **Centro di controllo → VM Windows → Aggiungi un'app Windows con Wine**: scegli un profilo (7-Zip, PuTTY, WinSCP,
   Notepad++, vecchio programma .NET Framework 4.x) o *Altro programma…*, poi il programma di installazione: un file,
   oppure **Dalla cartella condivisa** se i Criteri di gruppo ne indicano una (letta con il tuo ticket Kerberos).
   **Installa e aggiungi al menu**.
   **Un clic** per il catalogo (7-Zip, PuTTY, Notepad++, WinMerge, Sumatra PDF): scegli il profilo e premi **Installa
   e aggiungi al menu** senza scegliere un file. Il programma di installazione arriva dalla cartella condivisa se lo
   contiene, altrimenti dal sito ufficiale del produttore in HTTPS, tramite il proxy della sessione; versione,
   dimensione e SHA-256 sono fissati in Omarchy Enterprise e un file diverso viene cancellato senza usarlo. I programmi
   di installazione verificati restano in `~/.cache/omarchy-enterprise/installers`. I Criteri di gruppo possono vietare
   i download (*I programmi del catalogo possono essere scaricati dai siti ufficiali*).
3. L'app è nel menu di Omarchy insieme alle RemoteApp; ogni app ha **Apri con: Automatico / Wine / VM Windows**.

**Quando Wine non ce la fa** (app del catalogo, VM Windows configurata): se Wine non riesce a installare il programma,
o il programma si chiude con un errore entro 30 secondi al primo avvio, l'app passa alla VM Windows e ci resta
(ricordato, indicato nella pagina). Al successivo avvio si apre in Windows il suo programma di installazione:
installalo lì una volta, poi riapri l'app dal menu. Una regola dei Criteri di gruppo che impone Wine non viene mai
scavalcata. I programmi fuori dal catalogo segnalano solo l'errore.

Compatibilità onesta: i profili dicono cosa funziona con Wine; i programmi che richiedono la VM non vengono mai aperti
con Wine per scelta dell'utente. Un programma senza profilo si può provare, senza garanzie. La pagina indica anche il
programma Linux equivalente.

| Profilo | Con Wine | Su Linux c'è anche |
|---|---|---|
| 7-Zip, PuTTY | provate su Omarchy Enterprise | 7zip / File Roller, putty / ssh |
| WinSCP, Notepad++, KeePass 2, IrfanView, WinMerge, Sumatra PDF | segnalate funzionanti dalla comunità Wine: da provare | FileZilla, editor di Omarchy, KeePassXC, visualizzatore di immagini, Meld, lettore PDF |
| Vecchi programmi .NET Framework 4.x | installa prima .NET 4.8 (circa 10 minuti); WinForms di solito va, WPF spesso no | |
| Microsoft Teams | non funziona: usa la **web app** (*Aggiungi al menu* nell'elenco) | Teams nel browser: chiamate con microfono, webcam e condivisione schermo |
| Microsoft 365 / Office, Adobe Acrobat, anti-cheat / DRM / driver del kernel, chiavette di licenza USB, firma con smart card, driver di periferiche | **richiede la VM Windows** | |

**Microsoft Teams** è la web app su Omarchy (Microsoft non fa un'app Teams per Linux, e le chiamate nella VM
porterebbero l'audio due volte via RDP). *Aggiungi al menu* nell'elenco (o `winapp add-web teams`) esegue
`omarchy-webapp-install` per `https://teams.cloud.microsoft/`; alla prima chiamata il browser chiede il microfono:
consentilo. Le chiamate preferiscono UDP 3478–3481 verso Microsoft; se il firewall o il proxy le bloccano, Teams
ripiega su TCP 443 con qualità più bassa. In una sessione Desktop remoto verso Omarchy, Teams usa il microfono del
client quando mstsc registra da quel computer (*Audio remoto → Registra da questo computer*).

**Programma senza installazione (.exe)**: un programma che parte da solo (senza installer) viene copiato nel prefisso
dell'app (`C:\Programs\<app>`), con tutta la sua cartella se ha bisogno dei file accanto; l'originale può restare su
una chiavetta USB o in una cartella di rete. Riga di comando: `winapp add-wine FILE.exe --portable [--folder] --name NOME`.

**Automatico**: decide il profilo; un programma senza profilo si apre nella VM, oppure con Wine se il PC non ha la VM.
L'amministratore decide centralmente con i Criteri di gruppo (*App Windows: Wine o VM Windows*): motore predefinito,
regole per app (nome del valore = profilo come `7zip` o file del programma come `winword.exe`; valore = `auto`, `wine`
o `vm`), se gli utenti possono cambiarlo, cartella condivisa dei programmi di installazione.

Riga di comando: `omarchy-enterprise winapp profiles | add-wine INSTALLER [--profile ID] [--name N]
[--program PERCORSO] [--from-share] | add-catalog ID | installers [--profile ID] | engine ID auto|wine|vm`.


## Apri con Windows

In File (Folio), clic destro su un programma, un installer o uno script PowerShell di Windows → **Apri con
Windows**. Negli altri file manager scegli **Windows** in *Apri con*. La voce compare solo per i file `.exe`, `.msi` e
`.ps1`: i documenti si aprono con le app di questo PC e i file `.bat`/`.cmd` non sono proposti (non si possono
firmare e nessun criterio li controlla). Omarchy Enterprise sceglie dove eseguire il file:

- **Programma o installer** (`.exe`, `.msi`): con Wine su questo PC in un prefisso dedicato (`windows-programs`), a
  meno che i Criteri di gruppo indichino la VM (regola per il nome del file, come `setup.exe`, o motore predefinito
  `vm`) o Wine manchi. Se si chiude con un errore entro 30 secondi, si apre invece nella VM (salvo regola che impone
  Wine).
- **Script PowerShell** (`.ps1`): sempre nella VM Windows (Wine non ha PowerShell), con
  `powershell.exe -NoExit -File \\tsclient\home\…`: la finestra resta aperta per leggere l'output. Il file deve
  essere nella cartella home. Vale il criterio di esecuzione di Windows, mai scavalcato: il predefinito di Windows 11
  (*Restricted*) non esegue nessuno script, quindi impostane uno da Criteri di gruppo (*Attiva l'esecuzione di
  script*), per esempio *Consenti solo script firmati*. Gli script da `\\tsclient` contano come remoti: con
  *RemoteSigned* devono essere firmati anche loro.

**Conferma.** Prima che un programma, un installer o uno script parta, una finestra mostra nome e cartella, SHA-256 e firma
Authenticode: firmatario, autorità che ha emesso il certificato, autorità radice e data della firma (dalla marca
temporale). *Apri* è blu con firma valida, rosso negli altri casi; Invio da solo annulla.

| Firma | Significato | Si apre |
| --- | --- | --- |
| Valida | integra, e la catena arriva a un'autorità radice di questo PC | dopo la conferma |
| Integra, autorità sconosciuta | integra, ma la radice non è tra quelle del PC | dopo la conferma |
| Nessuna firma | il programma non è firmato | dopo la conferma |
| Modificato dopo la firma, firma rotta, non è un programma Windows | — | mai |

Le autorità radice sono quelle di `/etc/ssl/certs` (elenco Mozilla) più i certificati PEM o DER che l'amministratore
mette in `/etc/omarchy-enterprise/code-signing-roots/`. L'elenco Mozilla non contiene le radici solo per la firma del
codice di cui Windows si fida (per esempio *GlobalSign Code Signing Root R45*, usata da Notepad++): esportale da un
PC Windows (*certmgr.msc → Autorità di certificazione radice attendibili*) per fidarti anche qui. La revoca non viene
controllata; la firma dei file `.msi` non viene controllata; quella degli script `.ps1` la controlla Windows quando
li esegue.

**Registro.** Ogni file aperto con Windows finisce nel journal di sistema: utente, file, SHA-256, stato della firma e
firmatario, la risposta (`opened`, `cancelled`, `blocked`, `moved-to-vm`) e dove è stato eseguito
(`engine=wine|vm`). L'uid dell'utente lo aggiunge il journal stesso. Gli amministratori lo leggono con:

    journalctl -t omarchy-enterprise-open

Riga di comando: `omarchy-enterprise winapp open FILE…` (chiede conferma in una finestra; senza sessione grafica non
parte nulla).

## Accelerazione GPU (sperimentale)

Per impostazione predefinita la VM Windows usa il rendering software (`GPU_PASSTHROUGH=off`). Per i normali
programmi d'ufficio e le console di amministrazione su RDP/RemoteApp locale, una GPU dedicata non porta
benefici apprezzabili e non è consigliata.

> **Non è per il gaming.** Il passthrough GPU in Omarchy Enterprise è pensato solo per applicazioni Windows
> che richiedono davvero grafica hardware (come CAD o visualizzatori grafici), non per i giochi:
> RDP/RemoteApp introduce latenza e molti sistemi anti-cheat bloccano le macchine virtuali. Per giocare su
> Linux la strada consigliata è Steam con Proton, che Omarchy installa direttamente dal proprio menu. Questa
> funzione è distinta anche dall'opzione `umu-launcher`/Proton di Omarchy Enterprise per le app Windows da
> ufficio sul PC host.

Per una configurazione completa su un PC con due GPU (configurazione di avvio, modalità della GPU, Looking Glass)
vedi la [guida al passthrough completo della GPU](gpu-passthrough.md) (`omarchy-enterprise gpu`, basato sul lavoro di
Sławomir Andreasik, omacom/omarchy#3454).

### Controllo dell'hardware

Esegui `omarchy-enterprise winapp gpu status` (o `omarchy-enterprise winapp doctor`) per verificare in sola
lettura i gruppi IOMMU, le GPU PCI presenti e il supporto SR-IOV.

### Modalità supportate (opt-in)

- **Nessuna (`GPU_PASSTHROUGH=off`, predefinita)**: la scelta più sicura; compatibile con la sospensione
  automatica (`docker pause`).
- **Seconda GPU dedicata via VFIO (`GPU_PASSTHROUGH=vfio`)**: passa una seconda GPU non primaria tramite
  `vfio-pci` al container `dockur/windows` (`/dev/vfio/vfio`, `/dev/vfio/<gruppo>`, `ARGUMENTS` di QEMU con
  `-device vfio-pci,host=...`, `memlock` illimitato). Omarchy Enterprise rifiuta di staccare la GPU che pilota
  lo schermo host (`boot_vga=1`) o l'unica GPU del PC.
- **Funzione virtuale Intel SR-IOV (`GPU_PASSTHROUGH=sriov`)**: passa una VF Intel SR-IOV se l'host usa un
  driver compatibile come [strongtz/i915-sriov-dkms](https://github.com/strongtz/i915-sriov-dkms) (DKMS fuori
  dal kernel). Omarchy Enterprise **non** installa mai moduli DKMS e **non** modifica mai il bootloader o i
  parametri del kernel. Il driver upstream `xe` presenta attualmente errori IOMMU DMA noti su iGPU Alder Lake-S.

### Attivazione e ripristino

1. Abilita VT-d / AMD-Vi nel BIOS UEFI e aggiungi manualmente `intel_iommu=on iommu=pt` (o
   `amd_iommu=on iommu=pt`) ai parametri del kernel, poi riavvia.
2. Attiva il passthrough dal **Centro di controllo → VM Windows → Accelerazione GPU (sperimentale)**, oppure da riga di comando come root:
   ```sh
   sudo omarchy-enterprise winapp gpu enable --mode vfio [--pci 0000:xx:yy.z]
   # oppure, con driver SR-IOV già installato e configurato:
   sudo omarchy-enterprise winapp gpu enable --mode sriov [--pci 0000:xx:yy.z]
   ```
3. Imposta `SUSPEND_AFTER_MINUTES=0` in `/etc/omarchy-enterprise/windows-vm.conf` finché il passthrough VFIO
   è attivo (`docker pause` non è in genere compatibile con dispositivi PCI VFIO) e ricrea il container con i
   dispositivi VFIO e `ARGUMENTS`.
4. Per annullare in qualsiasi momento e ripristinare il driver host precedente:
   ```sh
   sudo omarchy-enterprise winapp gpu disable
   ```

### Rischi e riferimenti upstream

- **Sperimentale**: il passthrough GPU è opt-in e non testato su hardware reale (1.2.4 e 1.3.0); vedi anche [gpu-passthrough.md](gpu-passthrough.md).
- I driver DKMS esterni (`i915-sriov-dkms`) possono rompersi con gli aggiornamenti del kernel su Arch/Omarchy
  e compromettere lo schermo host.
- L'opzione upstream `GPU: "Y"` + `/dev/dri` di `dockur/windows` è pensata per la transcodifica video su
  Linux, non come scheda grafica Windows; per Windows serve VFIO.
- Riferimenti: [dockur/windows](https://github.com/dockur/windows),
  [dockur/windows#22](https://github.com/dockur/windows/issues/22),
  [strongtz/i915-sriov-dkms](https://github.com/strongtz/i915-sriov-dkms).
