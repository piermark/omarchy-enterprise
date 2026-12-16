# Amministrazione dominio (strumenti di Active Directory)

`omarchy-enterprise-ad` porta su Omarchy l'amministrazione di Active Directory, sul modello di
RSAT di Windows. Si apre da **Control Center → Amministrazione dominio**, dalla voce di menu
**Active Directory** oppure con `omarchy-enterprise-ad --page users|dns|dhcp|gpo|sites|trusts|admincenter|adsi|pki|dfs|shares`.

Provato su Omarchy 4.6 con un dominio Active Directory reale (domain controller Windows Server,
server DHCP Windows, autorità di certificazione e file server).

## Accesso

Gli strumenti usano il ticket Kerberos dell'utente di dominio collegato. Senza ticket chiedono
una volta la password di dominio e tengono il ticket in una cache privata (permessi 0600 in
`$XDG_RUNTIME_DIR`), eliminata alla chiusura. Nessuna password viene salvata. È Active Directory
a decidere cosa può modificare ogni account: un utente di dominio legge, un amministratore modifica.

## Strumenti

| Strumento | Cosa fa | Come parla con il dominio |
| --- | --- | --- |
| Utenti e computer | Unità organizzative, utenti, gruppi, computer: crea, rinomina, sposta, elimina, reimposta password, abilita/disabilita, sblocca, membri dei gruppi; opzioni account (scadenza, password senza scadenza, smart card, delega), editor attributi, scheda Sicurezza | LDAP con cifratura Kerberos |
| DNS | Zone dirette e inverse, record (A, AAAA, CNAME, PTR, MX, TXT, SRV, NS), aggiornamenti dinamici, durata; server d'inoltro, inoltri condizionali, pulitura, svuota cache | RPC del server DNS; impostazioni del server via WinRM |
| DHCP | Ambiti (crea, modifica, elimina, attiva), lease, prenotazioni, esclusioni, opzioni di ambito e di server, failover, statistiche | WinRM |
| Criteri di gruppo | Crea, elimina, rinomina GPO; collega, scollega, applica, disabilita collegamenti; stato; blocco ereditarietà; impostazioni basate sul registro (Modelli amministrativi); filtro di sicurezza (vista) | LDAP e `samba-tool gpo` |
| Siti e servizi | Siti, subnet, collegamenti tra siti (costo, intervallo), sposta un domain controller in un altro sito | LDAP |
| Domini e trust | Livelli di funzionalità, master operazioni, trust (vista), suffissi UPN alternativi | LDAP |
| Centro di amministrazione | Cestino di Active Directory (cerca, ripristina, ripristina in, abilita), criterio password di dominio (vista), impostazioni password granulari | LDAP |
| Modifica ADSI | Tutti i contesti dei nomi (dominio, configurazione, schema), attributi testuali, autorizzazioni | LDAP |
| Autorità di certificazione | Richieste rilasciate, in sospeso, revocate e non riuscite; revoca, annulla revoca (sospensione), rilascia, rifiuta, pubblica il CRL; modelli da rilasciare | WinRM (`certutil`) e LDAP |
| Gestione DFS | Spazi dei nomi di dominio: cartelle, destinazioni, online/offline; gruppi di replica (vista) | WinRM |
| Cartelle condivise | Condivisioni, autorizzazioni di condivisione, sessioni, file aperti | WinRM |

## Più oggetti, CSV, LAPS, registro delle operazioni

- **Seleziona più oggetti** (pulsante con la spunta): spunta gli oggetti, poi *Azioni sulla selezione*:
  abilita, disabilita, sblocca, cambio password al prossimo accesso, aggiungi a / togli da un gruppo,
  sposta, elimina. Un errore non ferma gli altri; un riepilogo mostra l'esito di ciascuno.
- **Esporta l'elenco in CSV** (menu *Altro*): gli oggetti mostrati (cartella o ricerca) con nome, tipo,
  account, descrizione, stato e DN. Le celle che iniziano con `= + - @` ricevono un `'` davanti, così un
  foglio di calcolo non le esegue come formule.
- **Importa utenti da CSV**: *Salva un modello CSV* dà le colonne (`account, given_name, surname,
  display_name, password, upn_suffix, description, must_change, disabled, groups` — gruppi separati da
  `;`, file con virgola o punto e virgola). Un'anteprima mostra cosa verrà creato nella cartella corrente.
  Una riga senza password riceve una password casuale e l'utente viene creato **disattivato**: reimposta
  la password, poi attivalo. Non lasciare i CSV con password in cartelle condivise ed eliminali dopo l'uso.
- **Password LAPS** (menu del computer): mostra la password che il dominio conserva per il computer
  (Microsoft LAPS `ms-Mcs-AdmPwd`, o Windows LAPS in chiaro `msLAPS-Password`), nascosta finché non premi
  l'occhio, se il tuo account può leggerla; e *Chiedi al computer una nuova password al prossimo
  aggiornamento* (scadenza messa ad adesso, come fa LAPS UI). Le password Windows LAPS cifrate si leggono
  da Windows.
- **Registro delle operazioni** (menu *Altro*): ogni modifica fatta da questa console — ora, account,
  domain controller, operazione, oggetto, esito — in `~/.local/state/omarchy-enterprise/ad-operations.log`
  (permessi 0600). Non registra mai valori né password.

## Parco postazioni

**Parco postazioni** mostra tutte le postazioni del dominio (Omarchy e Windows; server e domain controller
esclusi) da Active Directory: sistema operativo e versione, UO, ultimo accesso (`lastLogonTimestamp`,
aggiornato da AD ogni 9-14 giorni), stato della password LAPS e se risponde ora su RDP (3389) o SSH (22) —
una connessione di un secondo dal tuo PC, senza inviare nulla. I riquadri contano PC Omarchy e Windows,
quelli raggiungibili, quelli non visti da 30 giorni, senza password LAPS valida e i PC Omarchy più vecchi
dell'ultima versione presente; un clic filtra l'elenco. Da ogni riga: password LAPS, proprietà, copia il
nome host.

I PC Omarchy Enterprise pubblicano la propria versione: l'unione al dominio scrive `operatingSystem` =
"Omarchy Enterprise" e `operatingSystemVersion` = "<versione> (Omarchy <versione>)", e ogni aggiornamento
dei Criteri di gruppo la aggiorna quando cambia, se il computer può scrivere quegli attributi sul proprio
oggetto (altrimenti non succede nulla e la riga di gpupdate lo dice).

## PowerShell

Lo strumento **PowerShell** esegue comandi e script su un computer Windows del dominio (domain
controller, server o PC, scelto in *Esegui su*) via WinRM con il tuo ticket Kerberos, senza password.
Sui domain controller ci sono i moduli ActiveDirectory, GroupPolicy, DnsServer e DHCP, quindi funzionano
i soliti script di dominio (`Get-ADUser`, `New-ADUser`, `Set-ADAccountPassword`, `Get-GPO`, …).

- Scrivi un comando o uno script intero, oppure apri un file `.ps1`; **Esegui** (Ctrl+Invio). L'output è
  nel riquadro in basso, gli errori in rosso; puoi salvare lo script o l'output.
- *Comandi pronti*: domain controller, replica, dcdiag, FSMO, account bloccati e inattivi, password in
  scadenza, computer per sistema operativo, GPO, ambiti DHCP, servizi fermi, spazio disco, ultimo riavvio
  (tutti in sola lettura).
- Ogni esecuzione è una sessione nuova: le variabili non restano tra un'esecuzione e l'altra; metti le
  righe collegate in un unico script.
- I permessi sono quelli del tuo account su quel computer. WinRM deve essere attivo (`Enable-PSRemoting`;
  già attivo di default su Windows Server). Per agire su un terzo computer partendo da un server
  (`Invoke-Command -ComputerName`) Kerberos richiede la delega: scegli direttamente quel computer in *Esegui su*.
- Quello che scrivi non viene salvato; il registro delle operazioni annota solo "powershell", il computer e l'esito.
- I PC Omarchy non sono destinazioni PowerShell: si gestiscono con i Criteri di gruppo, questa console e SSH.

## Server Windows via WinRM

DHCP, impostazioni del server DNS, autorità di certificazione, DFS e condivisioni si gestiscono con
Gestione remota Windows (WinRM), come fanno le console di Windows tramite PowerShell:

- WinRM deve essere attivo su quei server (`Enable-PSRemoting`, porta 5985; attivo di serie nelle
  versioni recenti di Windows Server) e raggiungibile dalla postazione.
- Autenticazione Kerberos con messaggi cifrati; la postazione esegue script PowerShell fissi e
  passa i valori solo come dati.
- Installa `python-pywinrm` e `python-pykerberos` (il supporto Kerberos di pywinrm richiede il
  modulo `kerberos`; `python-requests-kerberos` da solo non basta).

Directory, record e zone DNS e Criteri di gruppo richiedono i moduli Python di Samba (`samba`).

## Non coperti (usa Windows)

Creazione di trust, trasferimento dei master operazioni, impostazioni di sicurezza, script e
preferenze dei Criteri di gruppo, modifica del filtro di sicurezza delle GPO, Hyper-V e altri ruoli.

## Attenzione

- Abilitare il Cestino di Active Directory vale per tutta la foresta e non si annulla; servono gli
  Enterprise Admins.
- Modifica ADSI scrive senza i controlli degli altri strumenti.
- Prova le modifiche prima su oggetti di prova; ogni modifica è fatta con il tuo account e viene
  registrata dai domain controller come una modifica da Windows.

Migrazione di un utente da un vecchio PC Windows (file, segnalibri, unità, stampanti, programmi): vedi
[Migrazione da Windows](migration-from-windows.md).
