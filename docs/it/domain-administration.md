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
