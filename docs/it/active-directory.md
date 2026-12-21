# Active Directory

Usa la pagina Active Directory del [Control Center](control-center.md) per esaminare
la configurazione in bozza. Per una verifica sintetica usa il dominio DNS `ad.example.com`,
il realm Kerberos `AD.EXAMPLE.COM` e una postazione fittizia. Confronta le impostazioni
generate per Samba, SSSD e Kerberos con il disegno previsto.

- Samba ADS gestisce l'account macchina e la relazione di fiducia.
- SSSD risolve account e gruppi della directory tramite NSS e può partecipare
  all'autenticazione e al controllo degli accessi tramite PAM.
- Kerberos fornisce i ticket per i servizi compatibili. Una valutazione dal vivo
  richiede discovery DNS di AD funzionante, orologio sincronizzato, realm coerenti e
  credenziali valide. Un ticket da solo non dimostra che un client SMB lo stia usando.

Gli utenti di dominio accedono dalla schermata di accesso Enterprise (Omarchy 4.6, greetd)
o da SDDM; vedi [Accesso e SSH](sign-in-and-ssh.md), che tratta anche SSH per i gruppi
di dominio. Per amministrare il dominio stesso (utenti, DNS, DHCP, Criteri di gruppo e
altro) usa [Amministrazione del dominio](domain-administration.md). Provato su Omarchy 4.6.

Esamina separatamente la schermata di accesso. Mantieni disabilitato l'accesso di dominio
durante la valutazione del sorgente e conserva sempre un accesso amministratore locale
funzionante. Iscrizione, fiducia macchina, risoluzione delle identità, PAM, ticket
Kerberos e accesso grafico sono stati provati sulla postazione di riferimento contro un
dominio AD reale; ripetili su una postazione sacrificabile prima dell'uso in produzione.
Consulta [amministrazione](administration.md#active-directory-sssd-e-accesso-grafico)
per la diagnostica e i controlli di proprietà.
