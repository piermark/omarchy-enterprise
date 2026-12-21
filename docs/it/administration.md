# Guida dell'amministratore

## Criteri della postazione

Usa l'installer o la pagina File Server per configurare il profilo e salvare un
passaggio privato. Usa i comandi installati da un terminale amministratore autorizzato.
Esamina dipendenze e proprietà prima di usare il token a breve scadenza che corrisponde
all'input esatto e allo stato osservato.

```sh
omarchy-enterprise-admin operational status
omarchy-enterprise-admin operational deploy < deployment.json
omarchy-enterprise-admin operational deploy --approve REVIEW_TOKEN < deployment.json
omarchy-enterprise-admin operational rollback
omarchy-enterprise-admin operational recover
omarchy-enterprise-admin operational abort
```

Esamina rollback, recover o abort separatamente e fornisci il relativo token `--approve`
aggiornato solo dopo aver ispezionato lo stato corrente. Risolvi le divergenze prima di
agire. Il passaggio di policy gestisce solo il proprio profilo operativo e la policy SMB.
Mantieni esistenti le baseline di Guard, la configurazione degli hook, i dati utente e
le risorse preesistenti.

## Active Directory, SSSD e accesso grafico

Esamina i file generati per Samba ADS, SSSD e Kerberos nella pagina Active Directory.
Controlla il rilevamento di pacchetti e configurazioni con la procedura guidata.
Un amministratore autorizzato può usare `omarchy-enterprise-admin diagnose` e
`omarchy-enterprise ad-diagnostics` per i controlli locali. In un dominio sintetico
autorizzato separatamente, verifica la discovery DNS SRV, la sincronizzazione dell'ora,
la fiducia macchina Samba, la configurazione SSSD, la risoluzione NSS, poi PAM e SDDM.
I marcatori di identità di sistema preesistenti richiedono una verifica nativa della
fiducia e una revisione prima di qualsiasi iscrizione. L'iscrizione isolata in laboratorio
è descritta nell'aiuto dei comandi `omarchy-enterprise` lab. Preserva il blocco di
iscrizione e riconcilia stati locali e di directory ambigui con l'amministratore di
directory prima di riprovare. Iscrizione e accesso interattivo sono stati provati sulla
postazione di riferimento; l'accettazione su installazione pulita è in sospeso
(vedi [disponibilità](availability.md)).

Samba mantiene la fiducia macchina, SSSD risolve utenti e gruppi della directory e si
integra con PAM, e Kerberos fornisce i ticket per i servizi compatibili. Usa la revisione
dell'accesso grafico per ispezionare la configurazione SDDM. Mantieni disabilitato
l'accesso di dominio durante la valutazione del sorgente e conserva un accesso
amministratore locale per il ripristino.

## File server e Nautilus

Costruisci una policy con nomi leggibili, più condivisioni o server e gruppi AD
qualificati opzionali. Vedi [la policy sintetica](../../templates/file-servers.example.json).
Dopo il rilascio da parte dell'amministratore, apri File Server per vedere in anteprima
i segnalibri idonei e confermare la sincronizzazione come utente desktop con un ticket
Kerberos valido. Usa la stessa pagina per recuperare una transazione di segnalibri
interrotta o ripristinare l'ultimo checkpoint gestito. Per rimuovere una condivisione,
modifica e ridistribuisci la policy poi verifica la sincronizzazione, preservando le
normali voci personali esistenti. Dopo aver verificato una sincronizzazione completata,
usa Accetta segnalibri gestiti per archiviare il checkpoint e consentire la
sincronizzazione successiva. L'accesso ai servizi Kerberos dipende dal backend SMB del
desktop. Qualifica indipendentemente il meccanismo di autenticazione effettivo.
L'integrazione all'accesso resta facoltativa; l'accettazione SMB Kerberos dal vivo è
ancora in sospeso.

## Stampa

Individua le code locali e salva più definizioni IPP/IPPS driverless private nel Control
Center. Vedi le [definizioni sintetiche di stampanti](../../templates/printers.example.json).
Scegli nomi con prefisso `oe-` e al massimo una stampante predefinita.
`operational cups-create` legge un documento di definizione revisionato dallo standard
input. `cups-update` legge i campi `name`, `before` e `after` con il vecchio e il
nuovo URI IPP/IPPS. I controlli di ricevuta di proprietà, endpoint e lavori in sospeso
devono passare. `cups-undo-update` usa gli stessi campi con gli endpoint invertiti e
consente solo l'ultimo aggiornamento gestito. Il rollback delle code create usa
`cups-rollback`. Questi comandi amministrativi installati esaminano i piani. Le
modifiche richiedono una qualificazione separata e amministrazione esclusiva. Una
ricevuta in sospeso richiede la riconciliazione manuale di coda, lavori, marcatore,
endpoint e stato predefinito prima di riprovare.
Per gli aggiornamenti di endpoint, `cups-recover-update` verifica se l'endpoint è
rimasto invariato o ha raggiunto la destinazione. Con qualificazione separata e una nuova
approvazione riconcilia solo la ricevuta.

## Area di lavoro Windows

Usa il modulo della VM Windows per un'immagine Dockur fissata per digest, edizione,
archiviazione dedicata e capacità. Verifica il supporto KVM, TUN e filesystem. Un
amministratore qualificato deve approvare separatamente l'immagine e i supporti di
installazione con licenza valida. L'impostazione predefinita è l'avvio manuale con rete
disabilitata. Il disegno loopback separato lega solo localhost IPv4 e richiede un bridge
Docker interno dedicato, supporti offline revisionati, Docker Engine 28 o successivo e
isolamento dimostrato. FreeRDP richiede l'identità DNS del certificato, un certificato
guest attendibile, verifica rigorosa e NLA. Esamina un ID container gestito completo per
la diagnostica di avvio/arresto. Preserva lo storage del guest e riconcilia le operazioni
interrotte con il runtime. Ciclo di vita e connessione loopback restano controllati.
L'iscrizione nativa del guest Windows è autorizzata separatamente. L'RDP in entrata verso
la postazione Linux resta disattivato (OFF).

## Enterprise Guard, backup e ripristino

Enterprise Guard confronta la baseline della configurazione gestita. Esamina
l'[hook Pacman di esempio](../../templates/90-omarchy-enterprise-guard.hook.example)
e il suo ambito gestito prima di adottarlo. Preserva la baseline corrente ed esamina le
divergenze prima di aggiornarla. I file consegnati da un aggiornamento di `omarchy-enterprise` vengono
confrontati con il registro di pacman e aggiornano la baseline da soli (`[PACKAGE]`); ogni altra modifica viene
segnalata. Mantieni un accesso amministratore locale indipendente
e segui la [guida su filesystem e backup](installation.md#filesystem-e-ripristino).
Dopo un'interruzione, ispeziona il journal del flusso interessato ed esamina il relativo
piano di ripristino prima di emettere una nuova approvazione. Vedi
[risoluzione dei problemi](troubleshooting.md) per i sintomi comuni.

## Revisione di Desktop Remoto in entrata

Esegui `omarchy-enterprise remote-desktop --deployment-plan` per esaminare il listener
TCP pianificato, i cancelli di attivazione e il piano firewall con restrizione per
sorgente. Aggiungi `--check-port` per includere un controllo in sola lettura del
listener TCP. La porta pianificata predefinita è 3389 e la policy predefinita disabilita
l'accesso in entrata. Per esaminare una bozza, passa `--policy` con un file di
configurazione di proprietà da una directory attendibile. Il piano si applica al flusso
di amministrazione firewall esistente dell'host.

Il Control Center segnala lo stato osservato del servizio separatamente dalla prontezza
al rilascio. La gestione sessioni, l'accesso locale e di dominio e il reindirizzamento
dispositivi dal vivo richiedono provider runtime qualificati. Mantieni TLS e NLA
obbligatori.
