# Control Center

L'interfaccia desktop nativa usa GTK4, Libadwaita e PyGObject. Su una postazione
installata, apri **Omarchy Enterprise** dal menu desktop oppure usa
`omarchy-enterprise desktop` come utente normale.

La versione 1.2.0 è stata provata su Omarchy 4.6.1. Inizia dalla panoramica per
identificare quali configurazioni richiedono attenzione.
Usa le pagine Active Directory, File Server, Stampanti e VM Windows per esaminare o
salvare bozze. Esamina Sicurezza e Ripristino prima di approvare una modifica.
Esegui separatamente le azioni amministrative mirate da un terminale autorizzato.
Tieni i passaggi privati fuori dai sorgenti e dalle segnalazioni di problemi.

L'installer ha una voce desktop separata. Inizia con Standalone, esamina i file proposti
e usa una directory di destinazione privata per la valutazione del sorgente.
Consulta [installazione](installation.md) per i prerequisiti e
[disponibilità](availability.md) per l'ambito provato.

## Amministrazione del dominio

La pagina **Amministrazione del dominio** apre gli strumenti nativi Active Directory
(`omarchy-enterprise-ad`): Utenti e computer, DNS, DHCP, Criteri di gruppo, Siti e
servizi, Domini e trust, Centro di amministrazione, ADSI Edit, Autorità di
certificazione, Gestione DFS e Cartelle condivise. Ogni riga apre il relativo strumento.
La pagina mostra anche se i componenti sono installati: moduli Python di Samba per la
directory, `python-pywinrm` e `python-pykerberos` per i server Windows raggiunti via
WinRM. Vedi [Amministrazione del dominio](domain-administration.md).

## Accesso e SSH

La pagina **Accesso e SSH** mostra quale schermata di accesso è in uso e permette di
passare tra la schermata di accesso Enterprise (Omarchy 4.6, account di dominio e locali)
e SDDM, dal riavvio successivo. La seconda sezione attiva SSH per gli account di dominio
nei gruppi AD elencati, con o senza ticket Kerberos; gli account locali non sono
interessati. Entrambe richiedono autorizzazione amministratore. Vedi
[Accesso e SSH](sign-in-and-ssh.md).

## Proxy

La pagina **Proxy** imposta un unico proxy HTTP per ogni account, locale e di dominio:
browser, aggiornamenti (`pacman`, anche tramite `sudo`), curl e strumenti Python lo
usano dall'accesso successivo. Le eccezioni vengono raggiunte direttamente; la pagina
suggerisce gli indirizzi di loopback, il dominio Active Directory e le reti private.
Mantieni lì il dominio: gli strumenti Active Directory parlano in HTTP (WinRM) con i
server Windows. Vedi [Proxy](proxy.md).

## Desktop Remoto

Con il pacchetto `omarchy-enterprise-rdp` installato e configurato una volta con
`sudo oe-rdp-setup --allowed-group "domain users@example.com"`, la pagina **Desktop
Remoto** mostra il servizio dal vivo: se è in esecuzione e si avvia con il computer,
l'autenticazione Kerberos, la modalità di sessione, i gruppi AD autorizzati, i limiti di
multisessione e la privacy della console.

Modifica le impostazioni e scegli **Applica impostazioni**. Il Control Center chiede
l'autorizzazione amministratore, scrive `/etc/oe-rdp/oe-rdp.toml` (mantenendo un backup)
e riavvia il servizio; le connessioni RDP aperte vengono chiuse.

- **Workstation** (come Windows 11 Pro): l'utente collegato subentra sul proprio desktop.
  **Multisessione** (come Windows Server RDS): ogni utente autorizzato ottiene il proprio
  desktop.
- **Una sessione per utente**: un utente già collegato, alla postazione o da remoto,
  riprende quella sessione.
- **Sessioni**: *Mostra sessioni*, *Disconnetti* (il desktop resta in esecuzione) e
  *Disconnetti sessione* (chiude un desktop remoto; la sessione fisica non viene mai
  chiusa).

Le impostazioni di schermo, reindirizzamento e verifica certificati restano nella sezione
avanzata della pagina. I client si collegano con `mstsc /v:<nome host>`; consulta il
README di `omarchy-enterprise-rdp` per requisiti e risoluzione dei problemi.

## Directory LDAP

La pagina **Active Directory** include una sezione **Directory LDAP** per qualsiasi
server LDAP (OpenLDAP, FreeIPA o Active Directory su LDAP):

- *Usa per l'accesso* aggiunge un dominio SSSD (TLS è obbligatorio: `ldaps://` oppure
  `ldap://` con un certificato CA per STARTTLS) e consente i gruppi elencati.
- *Usa come rubrica aziendale* aggiunge la directory a Thunderbird.

La password dell'account di lettura viene inviata all'helper privilegiato sullo standard
input e non viene mai salvata dal Control Center. Se SSSD rifiuta le impostazioni, viene
ripristinata la configurazione precedente.

## Contatti e calendari

La pagina **Contatti e calendari** preconfigura Thunderbird per ogni utente: una rubrica
CardDAV e un calendario CalDAV (usa `{user}` nell'URL al posto del nome utente) e la
rubrica aziendale LDAP. Ogni utente inserisce solo la propria password la prima volta.
Thunderbird può essere installato dalla stessa pagina. **Importa un file vCard** verifica
un file `.vcf` e apre l'importazione della rubrica di Thunderbird.

## Policy aziendali opzionali (spente di default)

- **Active Directory**: include **SSO Kerberos nei browser** (lista domini SPNEGO per Firefox/Chromium) e
  **Avviso scadenza password** (notifica periodica di scadenza AD e avvio `kpasswd` dal desktop).
- **Accesso e SSH**: include **Blocco schermo e banner legale al login** (policy gestita `hypridle`/`hyprlock`
  solo per sessioni locali, escluse le sessioni `oe-rdp`; non disponibile finché mancano i due programmi, più un banner legale opzionale sulla schermata di
  accesso Enterprise).
- **File Server**: include **Unità di rete al login** (montaggio SMB asincrono dopo il login per gruppo AD tramite
  servizio utente systemd, senza modificare PAM).
- **Aggiornamenti e ripristino**: include **Policy aggiornamenti** (finestra pianificata in sola notifica o
  applicazione con snapshot `snapper` prima di aggiornare e nessun riavvio automatico; si aggiorna tutto il sistema,
  kernel compreso, e dopo un nuovo kernel compare *Riavvia per usare il nuovo kernel*). Se sono in attesa `samba`,
  `sssd`, `krb5`, `omarchy` o `omarchy-settings` non si installa niente e gli utenti vengono avvisati: aggiorna a
  mano con `omarchy update`. Con *Desktop remoto in entrata (RDP)* attivo bloccano gli aggiornamenti anche `hyprland`,
  `aquamarine` e `hyprutils`: dopo l'aggiornamento a mano verifica il Desktop remoto (`oe-rdp-compat check` e una
  connessione vera).
  Non si installa niente finché è aperta una sessione di Desktop remoto, anche scollegata: ci riprova l'esecuzione
  dell'ora successiva dentro la finestra. Se succede da più di 7 giorni la pagina mostra un avviso, senza chiudere o
  installare niente forzatamente. Durante l'installazione dei pacchetti il computer rifiuta di spegnersi, riavviarsi o
  sospendersi; se non si può garantire, o se un altro programma sta installando pacchetti, non si installa niente, gli
  utenti vengono avvisati e ci riprova l'esecuzione successiva. Se
  falliscono il controllo, lo snapshot o l'aggiornamento, gli utenti vengono avvisati e la pagina mostra il motivo e il
  numero dello snapshot per tornare indietro (`omarchy snapshot restore`).
