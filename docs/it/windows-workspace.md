# Area di lavoro Windows opzionale

Usa il modulo dell'area di lavoro Windows per esaminare un'immagine guest fissata per
digest, edizione, capacità disco e archiviazione dedicata. Una valutazione dal vivo
richiede supporti con licenza valida e impostazioni di runtime e rete approvate
separatamente. Controlla il supporto KVM, TUN e filesystem prima di approvare un piano.

L'avvio manuale è predefinito e la rete è disabilitata per impostazione predefinita.
Mantieni i backup dei dischi guest separati dagli snapshot della postazione. Valuta Btrfs
per lo storage guest dedicato ed esamina le impostazioni I/O durante la qualificazione.
I guest Windows con Dockur, Docker e QEMU, lo storage dedicato e l'avvio manuale sono
stati provati sulla postazione di riferimento. Il percorso di connessione loopback e
l'isolamento di rete del guest richiedono ancora accettazione.
L'RDP in entrata verso la postazione Omarchy resta una [voce di roadmap](../../ROADMAP.md).
Vedi [amministrazione area di lavoro Windows](administration.md#area-di-lavoro-windows).

## Connessioni in entrata verso Omarchy

Il laboratorio RDP nativo sperimentale mira al client standard Microsoft Connessione
Desktop remoto e a una sessione Hyprland indipendente. La sua porta TCP supervisionata
one-shot è 13389. L'accettazione mstsc autenticata resta in sospeso. La porta di
produzione pianificata è 3389. L'attivazione in entrata è disabilitata nella policy
predefinita. Vedi la [revisione amministrativa](administration.md#revisione-di-desktop-remoto-in-entrata).
