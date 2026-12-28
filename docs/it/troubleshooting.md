# Risoluzione dei problemi

| Sintomo | Verifica |
| --- | --- |
| Firma o pin rifiutati | Confronta il fingerprint primario verificato, la firma e l'archivio con i dettagli di rilascio attendibili del manutentore. |
| Bootstrap fallisce il preflight | Verifica il riconoscimento della versione Omarchy, i mount supportati scrivibili e lo spazio libero. Risolvi i pacchetti mancanti da repository attendibili. |
| La procedura guidata nativa non si avvia | Apri una sessione desktop normale. Conferma i prerequisiti PyGObject, GTK4 e Libadwaita. |
| La cartella di staging ha stato in sospeso | Esamina recupero o annullamento per la stessa cartella privata usando l'installer o `provision-image --help`. |
| Approvazione rifiutata | Genera un nuovo piano dal passaggio originale. Confronta le modifiche di proprietà e dipendenze prima dell'approvazione. |
| Voce SMB mancante | Controlla il rilascio della policy attendibile, l'appartenenza ai gruppi nativi, il ticket e il registro segnalibri privato. |
| Conflitto stampante | Verifica localmente descrizione di proprietà, endpoint e lavori in sospeso. Conserva la ricevuta interrotta per la riconciliazione. |
| Gli schermi si spengono e si riaccendono sulla schermata di blocco | Accesso e SSH → Prova i monitor, poi Tieni collegato per il monitor che si scollega; riavvia. Vedi [accesso](sign-in-and-ssh.md#schermi-che-si-riaccendono-sulla-schermata-di-blocco). |
| Una stampante stampa pagine di codice | Stampanti → Aggiungi PJL sulla coda. Vedi [stampanti](printers.md#una-stampante-stampa-pagine-di-codice). |
| Guest Windows irraggiungibile | Conserva disco e container. Verifica identità dichiarata, stato del ciclo di vita, supporto certificati FreeRDP e qualificazione di rete. |

Per errori di identità di dominio, controlla il DNS usato da SSSD per scoprire AD, la
sincronizzazione dell'orologio, la fiducia macchina Samba e la risoluzione identità SSSD
prima di esaminare PAM o SDDM. Mantieni disponibile una sessione amministratore locale e
lascia disabilitato l'accesso grafico di dominio durante la valutazione del sorgente. Vedi
la [guida dell'amministratore](administration.md#active-directory-sssd-e-accesso-grafico)
e la [policy di sicurezza](../../SECURITY.md) prima di condividere la diagnostica.

## Desktop Remoto in entrata sperimentale

Controlla la prontezza al rilascio del Control Center prima di diagnosticare un listener.
Il gateway di produzione resta bloccato. Per una prova di sviluppo autorizzata, registra
separatamente ammissione TCP, verifica certificato peer, autenticazione, associazione
sessione, attivazione e primo frame visibile. Uno snapshot Wayland locale stabilisce la
prontezza della cattura. Un handshake incompleto può comunque essere seguito da una
pulizia ordinata di worker e credenziali. Usa solo una build verificata dal sorgente
corrente e un certificato che il client possa verificare sotto la policy esistente prima
dell'invio delle credenziali.
