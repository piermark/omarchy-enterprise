# Migrazione da Windows

Sposta un utente da un vecchio PC Windows del dominio a un PC Omarchy Enterprise in un passaggio: file, segnalibri
del browser, unità di rete mappate, stampanti condivise e l'elenco dei programmi del vecchio PC con dove gira
ciascuno su Omarchy. La avvia un tecnico; sul vecchio PC non si installa nulla e il vecchio PC viene solo letto.

## Prima di iniziare

- **Il tecnico** è un amministratore di dominio (o un account amministratore del vecchio PC), collegato al PC
  Omarchy con un ticket Kerberos (l'accesso di dominio lo crea). I diritti di amministratore sono quelli che Windows
  stesso chiede per leggere `C$` e usare WinRM su un PC.
- **L'utente** ha fatto almeno un accesso sul PC Omarchy (la cartella home nasce al primo accesso).
- **Il vecchio PC** è acceso e raggiungibile: *Condivisione file e stampanti* (SMB, porta 445) per file e segnalibri;
  *Gestione remota Windows* (WinRM, porta 5985, `Enable-PSRemoting`) per unità, stampanti, cartelle spostate e
  programmi. Senza WinRM file e segnalibri si spostano comunque (da `C:\Users\<utente>`).
- Pacchetti: `smbclient` (e `cups` per le stampanti); `python-pywinrm` e `python-pykerberos` per WinRM.

## Avvio

Centro di controllo → **Amministrazione dominio** → **Migrazione da Windows**: il vecchio PC (es. `PC-01`), l'utente
(`utente`, `DOMINIO\utente` o `utente@dominio`), le parti da spostare. **Anteprima** mostra cosa verrebbe spostato;
**Migra** lo sposta (autorizzazione di amministratore chiesta una volta). Riga di comando, come tecnico:

    sudo omarchy-enterprise services-apply migrate --from PC-01 --user alice --ccache "$KRB5CCNAME" [--dry-run] \
        [--only files,bookmarks,drives,printers,apps]

## Cosa va dove

| Su Windows | Su Omarchy |
| --- | --- |
| Desktop, Documenti, Immagini, Musica, Video, Download | le cartelle dello stesso tipo dell'utente (es. *Documenti*), con sottocartelle e date |
| Cartelle spostate da Windows (OneDrive, altra cartella di `C:`) | copiate da dove sono davvero |
| Cartelle reindirizzate su un server (`\\server\…`) | non copiate: sono già sul server (elencate nel rapporto) |
| Segnalibri di Edge, Chrome, Firefox | una cartella *From Windows (Edge)*… nella barra dei segnalibri di Chromium/Chrome (se il browser è chiuso) e `Bookmarks from Windows.html` in Documenti |
| Unità di rete mappate (`Z:` → `\\server\condivisione`) | segnalibri del file manager (`smb://server/condivisione`), aperti con il ticket Kerberos dell'utente |
| Stampanti condivise (`\\printserver\stampante`) e la predefinita | code di stampa (`oe-smb://…`) che stampano tramite il print server con il ticket Kerberos di chi stampa; driver generico come per le stampanti del Desktop remoto (PostScript, PCL o PDF) |
| Programmi installati | il rapporto: Wine su Omarchy (catalogo), web app (Teams), VM Windows, programma Linux o nessuna corrispondenza |

**Anteprima** mostra anche la dimensione di ogni cartella e il totale. I file dati di Outlook (`.pst`, `.ost`) non
vengono copiati se non è attivo *File dati di Outlook* (`--outlook`): spesso pesano molti GB e la posta resta sul
server di posta. Durante la migrazione il Centro di controllo mostra il passo in corso e i minuti trascorsi.

Un file non sostituisce mai uno già presente su Omarchy: la copia si salva come `nome (Windows).ext`. Collegamenti
(`.lnk`), `desktop.ini`, `Thumbs.db` e file di blocco di Office (`~$…`) vengono saltati. Il rapporto si salva nei
Documenti dell'utente (`Migration from PC-01.txt`).

## Password del browser

Non vengono spostate: Edge e Chrome le cifrano su Windows con una chiave legata all'accesso dell'utente (DPAPI),
che il tecnico non può leggere. Il rapporto in Documenti spiega all'utente come spostarle in due minuti:

1. Sul vecchio PC, in Edge: Impostazioni → Profili → Password → ⋯ → **Esporta password** (Chrome: Impostazioni →
   Password → Esporta password). Ne esce un file `.csv`.
2. Su Omarchy, in Chromium o Chrome: `chrome://password-manager/settings` → **Importa password** → il `.csv`.
3. Cancella il `.csv` ovunque: contiene le password in chiaro.

Con la sincronizzazione del browser (account Microsoft o Google) o un gestore di password aziendale basta accedere lì.

## Sicurezza

- Il vecchio PC si legge con il ticket del tecnico; il passo privilegiato controlla che il file del ticket sia
  dell'account che ha chiesto la migrazione. Nessuna password viene chiesta o salvata.
- SMB è firmato e i messaggi WinRM sono cifrati. Lo script WinRM legge soltanto (il registro dell'utente viene
  caricato in lettura se l'utente non è collegato e scaricato alla fine).
- Su Omarchy scrive tutto un processo che gira **come l'utente** (mai root dentro la home).
- Il journal di sistema registra ogni migrazione con uid del tecnico, utente, vecchio PC e conteggi, senza nomi di
  file: `journalctl -t omarchy-enterprise-migrate`.

## Limiti

- Dati in AppData (impostazioni di altri programmi), file PST di Outlook e posta non vengono spostati; i dati di
  Outlook restano in Exchange/Microsoft 365.
- I file aperti sul vecchio PC si copiano come salvati l'ultima volta; un file bloccato da Windows viene saltato
  (il rapporto lo dice).
- Con il driver PCL le stampanti stampano in bianco e nero; PostScript o PDF danno il colore sulle stampanti che li
  leggono.
