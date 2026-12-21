# File server e Nautilus

Usa la [policy SMB sintetica](../../templates/file-servers.example.json) per esaminare
nomi leggibili delle condivisioni e regole opzionali per gruppi. Dopo che un
amministratore ha revisionato e distribuito una policy approvata su un sistema
qualificato, visualizza in anteprima i segnalibri Nautilus idonei in File Server.
Esamina la policy e mantieni i tuoi segnalibri personali prima di confermare la
sincronizzazione come utente desktop.

Verifica il meccanismo effettivo di autenticazione SMB con il backend desktop.
Sono necessari un ticket Kerberos valido e un supporto GVFS SMB correttamente
configurato; l'accettazione SMB Kerberos dal vivo è ancora in sospeso. Usa Ripristina o
Recupera per modifiche gestite interrotte o indesiderate, poi accetta un checkpoint
verificato prima di una nuova sincronizzazione.
Vedi [amministrazione segnalibri gestiti](administration.md#file-server-e-nautilus).
