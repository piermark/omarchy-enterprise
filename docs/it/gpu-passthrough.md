# Passthrough completo della GPU (sperimentale)

GPU passthrough based on the work of Sławomir Andreasik (omacom/omarchy#3454), suggested by Dave (@emmybearretro) in #3

Gli script di [omacom/omarchy#3454](https://github.com/omacom/omarchy/pull/3454) (MIT, commit `30257e2`) danno una
**seconda** scheda grafica alla VM Windows: Windows disegna con una GPU vera (CAD, visualizzatori grafici, video
hardware) e, con Looking Glass, il suo desktop appare su Omarchy con pochissima latenza. Omarchy Enterprise li
installa in `/usr/lib/omarchy-enterprise/gpu-passthrough/`, con le modifiche elencate in
`/usr/share/doc/omarchy-enterprise/gpu-passthrough/CHANGES.md`, dietro un solo comando: `omarchy-enterprise gpu`.

> **Le normali app Windows non ne hanno bisogno.** Word, Excel, Edge, console di gestione e quasi tutti i programmi
> d'ufficio restano su RemoteApp (vedi la [guida alla VM Windows](windows-vm.md)). Passthrough e Looking Glass servono
> solo per il desktop Windows completo su una GPU dedicata.

## Sperimentale

- **Disattivato per impostazione predefinita.** Non cambia nulla finché non esegui `omarchy-enterprise gpu setup
  --experimental` e scrivi `YES`.
- **Rischio: schermo nero al primo riavvio** se Omarchy parte sulla GPU data a Windows. Prima di iniziare imposta nel
  firmware (BIOS/UEFI) *Primary display* = GPU integrata (IGD), collega i monitor alla scheda madre e leggi il
  ripristino qui sotto **prima** della configurazione.
- **Con una sola GPU non è possibile**: Omarchy la usa per il proprio schermo. Il comando lo dice e non cambia nulla.
- Provato dall'autore originale su GPU dedicate NVIDIA e AMD con Omarchy 3.1-3.2. Omarchy Enterprise l'ha adattato a
  Omarchy 4.x (vedi sotto) e controllato con file simulati; non è ancora stato provato su un PC reale con due GPU.

## Prima controlla (sola lettura)

```sh
omarchy-enterprise gpu diagnose
```

Non cambia nulla (senza root). Mostra virtualizzazione della CPU, IOMMU e relativi parametri del kernel, bootloader,
ogni GPU con driver, monitor, programmi che la tengono aperta e gruppo IOMMU, e un esito: *non possibile* (una sola
GPU, virtualizzazione spenta nel firmware, IOMMU spento di proposito con `iommu=off`, tutte le GPU in uso),
*possibile dopo la configurazione* o *possibile*. Anche in Centro di controllo → VM Windows → *Passthrough completo
della GPU (sperimentale)* → *Controlla*.

## Configurazione

```sh
omarchy-enterprise gpu setup --experimental
```

Eseguilo come il tuo utente (non con `sudo`). Mostra la diagnosi e i rischi, chiede `YES`, poi:

1. **Backup**: `sudo` chiede la password una volta e salva una copia esatta (contenuto, permessi, proprietario) di
   ogni file che la configurazione può cambiare: riga di comando del kernel, configurazione dell'initramfs,
   `/etc/modprobe.d`, regole udev, `/etc/environment`, i tuoi `~/.config/uwsm/env*`, e i tuoi gruppi.
2. **La procedura originale** chiede prima di ogni modifica; le modifiche a bootloader, parametri del kernel e
   initramfs vengono fatte solo dopo la tua conferma.
3. Se la procedura si ferma o fallisce, ogni file viene rimesso dal backup.
4. **Riavvia.** Poi `omarchy-enterprise gpu info verify`.

**Su Omarchy 4.x** (avvio gestito da Omarchy, Limine o systemd-boot) la configurazione segue il metodo di Omarchy e
non tocca i suoi file: i parametri del kernel (`intel_iommu=on` o `amd_iommu=on`, `iommu=pt`) vanno in un gruppo
proprio con `omarchy-boot-cmdline set gpu-passthrough …`, i moduli VFIO in
`/etc/mkinitcpio.conf.d/zz-omarchy-gpu-passthrough.conf` (che tiene fuori dall'initramfs anche i moduli NVIDIA di
Omarchy quando la GPU per Windows è NVIDIA), e le immagini di avvio vengono ricostruite con `omarchy-boot-rebuild`
(firme Secure Boot comprese). `iommu=off` nella riga del kernel ferma la configurazione. Con GRUB resta il
comportamento originale della #3454.

Differenze rispetto alla #3454: nessuna regola `sudoers` con `NOPASSWD` (ogni passo privilegiato chiede la password),
nessuna installazione automatica dall'AUR, nessun programma chiuso a forza per liberare la GPU (si ferma e li
nomina), il controllo dei monitor è sempre attivo, gli script non sono nel `PATH`. `omarchy-windows-vm` non è
incluso: Omarchy ha il suo, e Omarchy Enterprise usa la propria VM Windows.

## Uso della GPU

| Comando | |
|---|---|
| `omarchy-enterprise gpu status` | configurazione fatta o no, modalità attuale |
| `omarchy-enterprise gpu mode vm` | GPU alla VM Windows (`vfio-pci`) |
| `omarchy-enterprise gpu mode host` | GPU di nuovo a Omarchy (`nvidia` / `amdgpu`) |
| `omarchy-enterprise gpu mode none` | nessun driver (risparmio energetico) |
| `omarchy-enterprise gpu persistent on\|off` | GPU AMD con il "reset bug": su `vfio-pci` dall'avvio |
| `omarchy-enterprise gpu info status\|verify\|detect\|report\|diagnose` | rapporti della #3454 |

Prima che la GPU lasci Omarchy (`vm`, `none`) si controlla che **nessun programma la tenga aperta** e che **non
piloti alcun monitor**; altrimenti si ferma e spiega quale programma o monitor. Lo schermo di avvio e l'unica GPU non
lasciano mai l'host. Gli stessi pulsanti sono nel Centro di controllo (*GPU alla VM*, *GPU a Omarchy*, *Nessun
driver*): ognuno chiede conferma e apre un terminale, dove `sudo` chiede la password.

### Con il Desktop remoto (`omarchy-enterprise-rdp`)

Le sessioni remote separate (modalità multisessione) disegnano sul nodo di rendering della GPU dello schermo di
avvio, mai su una GPU assegnata a `vfio-pci` (`omarchy-enterprise-rdp` 1.3.0 o successivo; la 1.2.3 usava sempre
`/dev/dri/renderD128`). Per controllarlo:

```bash
/usr/lib/oe-rdp/oe-rdp-render-node    # il nodo di rendering usato dalle sessioni remote
```

Tieni il monitor sulla GPU che resta a Omarchy (schermo di avvio). `gpu mode vm` si rifiuta
finché un programma, comprese le sessioni remote, usa la GPU per Windows. Le connessioni alla sessione di postazione (l'utente al PC) non sono
interessate. Anche le sessioni remote leggono le variabili GPU che la configurazione scrive in `~/.config/uwsm/env*`;
non è stato provato su un PC con due GPU.

## Usare la GPU nella VM Windows (un pulsante)

Dopo la configurazione e il riavvio, **Centro di controllo → VM Windows → Usa la GPU nella VM** (oppure
`omarchy-enterprise gpu use-in-vm` in un terminale) fa tutto in un terminale; sudo chiede la password:

1. controlla che la configurazione sia fatta e installa Looking Glass se manca (prima elenca i pacchetti e chiede);
2. spegne la VM Windows (prima salva il lavoro), dà la GPU alla VM (`gpu mode vm`, con i suoi controlli: nessun
   monitor, nessun programma sulla GPU) e aggiunge `/etc/omarchy-enterprise/windows-gpu-compose.yml` ai file docker
   compose della VM: la GPU e la sua funzione audio, la memoria condivisa di Looking Glass e SPICE (tastiera, mouse,
   audio, appunti). Il container viene ricreato con esso; **il disco di Windows non viene toccato**: la modifica è
   rifiutata se i file compose darebbero al container cartelle diverse da quelle che ha ora. La sospensione
   automatica della VM viene spenta (non funziona con una GPU passata) e il valore precedente viene conservato;
3. avvia Windows e Looking Glass. Nel menu compare **Windows (GPU)**: la volta successiva ripete gli stessi passi (la
   VM e Looking Glass).

La prima volta, in Windows: installa il driver della scheda video (NVIDIA o AMD) e il programma host di Looking Glass,
e collega un monitor o un adattatore "dummy" (HDMI/DisplayPort) alla scheda: Looking Glass mostra quello che mostra
quell'uscita. Giochi e programmi 3D girano sul desktop intero di Windows in Looking Glass. Le app Windows del menu
continuano a funzionare (RemoteApp) e disegnano sulla GPU, anche Edge e Chrome (la loro accelerazione hardware non
viene più spenta); la loro immagine però passa dal Desktop remoto, quindi per i giochi è meglio Looking Glass. I giochi
con anti-cheat spesso rifiutano di girare in una macchina virtuale.

**Restituisci la GPU a Omarchy…** (`omarchy-enterprise gpu stop-using-in-vm`) annulla tutto: la VM viene ricreata dai
suoi file compose (stesso disco), la sospensione torna come prima, la GPU torna al PC e la voce di menu viene tolta.
Il pulsante richiede una VM Windows creata con docker compose (lo sono quella di Omarchy e quella di Omarchy
Enterprise); per un altro container spiega il motivo e non cambia nulla. Non ancora provato su un PC vero con due GPU.

**Dopo un riavvio** la GPU torna a Omarchy (`gpu mode vm` vale fino al riavvio; `omarchy-enterprise gpu persistent on`
la tiene su vfio-pci dall'avvio). **Windows (GPU)** nel menu, oppure il pulsante, la ridà alla VM (password) prima di
avviare Windows; un'app Windows aperta nel frattempo lo spiega invece di fallire. Mentre la GPU è nella VM la
sospensione automatica resta spenta, e **Annulla la configurazione** toglie prima la GPU dalla VM.

## Looking Glass (facoltativo)

Looking Glass mostra il desktop Windows della GPU passata alla VM in una finestra di Omarchy. Serve un monitor o un
connettore fittizio (dummy plug) su quella GPU.

```sh
omarchy-enterprise gpu looking-glass install   # elenca cosa installa e chiede prima di installare
omarchy-enterprise gpu looking-glass launch
```

Installa gli header del kernel (repository ufficiale) e `looking-glass` + `looking-glass-module-dkms` dall'AUR,
**solo dopo aver mostrato l'elenco e chiesto conferma**; l'helper AUR gira davanti a te, mai con `--noconfirm`.
Per Looking Glass il container della VM Windows deve avere il dispositivo IVSHMEM (negli `ARGUMENTS`: `-device
ivshmem-plain,id=shmem0,memdev=looking-glass -object
memory-backend-file,id=looking-glass,mem-path=/dev/kvmfr0,size=<MB>M,share=yes` e il dispositivo `/dev/kvmfr0`).
L'avvio usa il container e il file compose di `/etc/omarchy-enterprise/windows-vm.conf`.

## Annullare

```sh
omarchy-enterprise gpu setup --uninstall
```

Esegue la rimozione originale, poi rimette **ogni** file salvato prima della configurazione (contenuto, permessi,
proprietario), toglie le copie di backup create nel frattempo, ti toglie dai gruppi aggiunti (`kvm`, `video`) e
ricostruisce initramfs e voci di avvio solo se era cambiato un file di avvio. Poi riavvia. Anche dal Centro di
controllo (*Annulla la configurazione…*).

## Ripristino da schermo nero

1. Premi **Ctrl+Alt+F2** e accedi con il tuo utente.
2. Esegui `omarchy-enterprise gpu setup --uninstall` (o `omarchy-enterprise gpu setup --experimental` per
   riconfigurare).
3. `sudo reboot`.

A mano, come amministratore: `sudo omarchy-boot-cmdline unset gpu-passthrough`,
`sudo rm /etc/mkinitcpio.conf.d/zz-omarchy-gpu-passthrough.conf`, `sudo omarchy-boot-rebuild`, poi riavvia.

Se il PC non arriva nemmeno all'accesso testuale: nel menu di avvio (Limine: `E` sulla voce; systemd-boot: `e`; GRUB: `e`) togli
`intel_iommu=on`, `amd_iommu=on`, `iommu=pt` e `vfio-pci.ids=…` dalla riga del kernel, avvia, poi passi 1–3.
Prevenzione: *Primary display = IGD* nel firmware e monitor sulla scheda madre.

## Riconoscimenti e licenza

- Script di Sławomir Andreasik (GitHub `slawomir-andreasik`), dalla pull request omacom/omarchy #3454, licenza MIT,
  Copyright (c) David Heinemeier Hansson e i contributori di Omarchy; l'avviso di copyright è mantenuto in ogni file.
  La pull request è stata chiusa senza essere unita; Omarchy Enterprise prende il suo ultimo commit (`30257e2`) con
  la licenza MIT del repository Omarchy. Vedi [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md).
- Suggerito da Dave (@emmybearretro) nella issue #3.
