# Aggiornamenti, backup e ripristino

Mantieni un backup ripristinabile in modo indipendente e un accesso amministratore locale
funzionante. Gli snapshot Btrfs possono aiutarti a fare rollback dei subvolume coperti.
Verifica se home, punti di mount separati e dischi guest Windows richiedono backup
separati e prova il ripristino prima di fare affidamento sugli snapshot.

Prima di un aggiornamento, verifica le divergenze della baseline Guard, le ricevute in
sospeso e il pacchetto attendibile precedente. Dopo un aggiornamento fallito o interrotto,
ispeziona la transazione di Pacman e il journal del flusso interessato prima di riprovare.
Genera un nuovo piano di recupero o rollback, confronta il suo ambito di proprietà con
ciò che è effettivamente cambiato, quindi approva solo quell'operazione.

Per il recupero di segnalibri o CUPS, preserva l'ultimo checkpoint o ricevuta e
riconcilia prima lo stato corrente. Per lo staging Standalone, verifica la rimozione con
`./uninstall.sh --root "$stage"` nel terminale originale.
Vedi [flussi amministratore](administration.md) e
[risoluzione dei problemi](troubleshooting.md).
