# Sicurezza della postazione

Enterprise Guard controlla la configurazione gestita rispetto a una baseline salvata.
Esamina eventuali divergenze impreviste prima di aggiornare la baseline. Il pacchetto
fornisce un [hook Pacman di esempio](../../templates/90-omarchy-enterprise-guard.hook.example).
Esamina il suo ambito e l'ambito provato in [disponibilità](availability.md) prima di
attivarlo.

Mantieni il Control Center nella sessione utente normale, conserva un accesso
amministratore locale ed esamina le modifiche esatte proposte prima di concedere
l'approvazione. Archivia privatamente bozze di configurazione, ricevute, journal e backup.
Verifica ogni pacchetto distribuito rispetto al fingerprint attendibile del manutentore,
alla firma e alla lista di checksum.

Il desktop remoto in entrata resta spento. L'accesso grafico di dominio e l'integrazione
con la directory sono stati provati sulla postazione di riferimento; l'accettazione su
installazione pulita e l'isolamento del guest Windows sono in sospeso. Usa la
[policy di sicurezza](../../SECURITY.md) per segnalare privatamente una vulnerabilità.
