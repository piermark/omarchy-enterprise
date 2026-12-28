# Disponibilità delle funzionalità

Omarchy Enterprise è stato sviluppato su una postazione Omarchy fisica reale (la
*postazione di riferimento*) unita a un dominio Active Directory reale, non solo con test
offline o ambienti simulati. La versione 1.2.4 è stata provata su **Omarchy 4.6**
(Hyprland 0.57, aquamarine 0.16) su quella postazione; le novità della 1.3.0 (Windows su
richiesta, controllo prima dell'installazione, passthrough GPU sperimentale) sono coperte
solo dai test offline. Questa matrice separa ciò che è stato verificato lì da ciò che
richiede ancora accettazione per i pacchetti 1.3.0 (`omarchy-enterprise 1.3.0-10`,
`omarchy-enterprise-rdp 1.3.0-2`).

| Stato | Significato |
| --- | --- |
| `IMPLEMENTED` | La funzionalità è presente nella 1.3.0. |
| `OFFLINE_TESTED` | I test di regressione coprono l'ambito indicato con fixture e adapter. |
| `REFERENCE_HOST_TESTED` | Provata funzionalmente sulla postazione di riferimento durante lo sviluppo, nell'ambito indicato. |
| `PENDING_RELEASE_ACCEPTANCE` | Ancora da accettare per il pacchetto rilasciato, ad esempio su un'installazione Omarchy pulita, o provata finora solo in parte. |
| `ROADMAP` | Lavoro futuro; non disponibile nella 1.3.0. |

| Flusso | Stato | Ambito già provato | Accettazione rimanente (`PENDING_RELEASE_ACCEPTANCE`) |
| --- | --- | --- | --- |
| Distribuzione standalone, rollback e pacchettizzazione | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento: distribuzione standalone, rollback, aggiornamenti pacchetto. Ambiente Arch pulito: pacchetto firmato `0.5.0-1` installato dal repository pacman firmato con firme database e pacchetto verificate, 0 file alterati, rimozione pulita. Offline: staging, dry run e verifica pacchetto. | Installazione completa su una postazione Omarchy 4.6 pulita. |
| Control Center GTK4 | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento: avvio e navigazione GTK4/Libadwaita nativi. Offline: modelli UI e traduzioni. | Avvio dal pacchetto rilasciato su un'installazione Omarchy pulita. |
| Active Directory, Samba, SSSD e Kerberos | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento: iscrizione al dominio con Samba ADS, fiducia macchina e verifica Winbind, configurazione SSSD con integrazione NSS e PAM, autenticazione Kerberos e acquisizione ticket. Offline: revisione configurazione e diagnostica. | Ripetere l'iscrizione con il pacchetto rilasciato su un'installazione Omarchy pulita. |
| Accesso grafico e multi-utente | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento, Omarchy 4.6: schermata di accesso Enterprise greetd con selettore dominio / questo computer (account di dominio e locali), sorgenti directory ripristinate dopo aggiornamenti Omarchy; in precedenza, accesso grafico SDDM con account di dominio e locali, provisioning home di dominio, permessi amministrativi e integrazione multi-utente. Offline: revisione e staging facoltativo. | Integrazione su installazione pulita, incluso accesso dopo un aggiornamento di sistema. |
| File server (SMB, Nautilus/GVFS) | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` (parziale) | Postazione di riferimento: accesso a file server SMB e integrazione Nautilus/GVFS provati durante lo sviluppo. Offline: policy, segnalibri gestiti e ripristino. | Autenticazione SMB Kerberos dal vivo tramite GVFS e sincronizzazione segnalibri all'accesso. |
| Stampanti (CUPS) | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` (parziale) | Postazione di riferimento: scoperta stampanti CUPS e ispezione code. Offline: adapter di scoperta e piani code IPP/IPPS. | Modifiche code (creazione, aggiornamento endpoint, annullamento) e relativo ripristino. |
| Enterprise Guard, backup e ripristino | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento: controlli baseline Guard e relativo hook Pacman, backup configurazione e ripristino. Offline: policy e ripristino mirato. | Accettazione su installazione pulita e revisione hook per sito. |
| Area di lavoro Windows opzionale | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento: macchine virtuali Windows con Dockur, Docker e QEMU, configurazione storage VM e policy di avvio manuale. Offline: pianificazione e comportamento adapter. | Percorso connessione FreeRDP loopback e isolamento rete del guest su installazione pulita; i supporti con licenza restano responsabilità dell'utente. |
| Windows su richiesta, controllo prima dell'installazione (1.3.0) | `IMPLEMENTED`, `OFFLINE_TESTED` | Offline: avvio e ripresa dal lanciatore, pausa e spegnimento pulito per inattività, rinvio con sessioni aperte o Windows occupato, controllo prima dell'installazione. | Tutto su una VM Windows reale e un'installazione reale. |
| Passthrough GPU (1.3.0, sperimentale) | `IMPLEMENTED`, `OFFLINE_TESTED` | Offline: controllo in sola lettura, rifiuto su PC con una GPU, backup e ripristino completo, file di avvio di Omarchy 4.x con strumenti simulati. Postazione di riferimento: solo il controllo (una GPU, nulla cambiato). | Configurazione, modalità e annullamento su un PC reale con due GPU. |
| Desktop Remoto con accesso Active Directory (`omarchy-enterprise-rdp`) | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento, Windows 10 `mstsc` contro un dominio AD reale: TLS e NLA con Kerberos tramite account macchina (user-to-user), autorizzazione per gruppi AD, rifiuto NTLM per nome, subentro postazione, multisessione con desktop Hyprland indipendenti per due utenti AD e per lo stesso utente, una sessione per utente, privacy console (monitor spento, input locale disabilitato, blocco alla disconnessione), installato dal pacchetto. | Connessioni per indirizzo IP (NTLMv2 verificato dal dominio tramite winbind), rifiuto di un utente fuori dai gruppi consentiti e di un account disabilitato, test dal vivo di subentro, timeout disconnessione e inattività, accettazione su installazione pulita, revisione di sicurezza indipendente. |
| Gestione Desktop Remoto nel Control Center, menu terminale e compatibilità aggiornamenti | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento: stato servizio dal vivo, impostazioni, sessioni, verifica compatibilità dopo aggiornamenti, icona e traduzione italiana. Offline: ricompilazione della patch sessione remota dal sorgente ufficiale aquamarine 0.15.1 (applicabile anche a 0.16.0). | Ricompilazione dal vivo dopo un aggiornamento di aquamarine. |
| Directory LDAP, contatti e calendari (Thunderbird, CardDAV, CalDAV, vCard) | `IMPLEMENTED`, `OFFLINE_TESTED` | Offline: dominio LDAP SSSD, AutoConfig Thunderbird e validazione vCard, applicazione con rollback. | Test dal vivo contro un server LDAP e un server CardDAV/CalDAV. |
| Amministrazione Active Directory (`omarchy-enterprise-ad`, pagina Amministrazione del dominio) | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` (lettura) | Postazione di riferimento, Omarchy 4.6, dominio AD reale: tutti gli 11 strumenti aperti con elenco dati dal vivo come amministratore di dominio (directory, DNS, Criteri di gruppo, siti, trust, Cestino, ADSI e via WinRM DHCP, impostazioni server DNS, autorità di certificazione, DFS, condivisioni). Offline: operazioni directory su database LDB locale, script e validazione. | Modifiche ad AD dagli strumenti (crea, modifica, elimina) sul dominio reale. |
| Proxy HTTP di sistema (Control Center → Proxy) | `IMPLEMENTED`, `OFFLINE_TESTED` | Offline: blocco `/etc/environment`, drop-in sudo verificato con `visudo -c`, rollback, rifiuto valori non validi. | Browser, `sudo pacman` e strumenti Active Directory osservati dal vivo dietro un proxy reale. |
| SSH per account di dominio in gruppi AD scelti | `IMPLEMENTED`, `OFFLINE_TESTED`, `REFERENCE_HOST_TESTED` | Postazione di riferimento, Omarchy 4.6: accesso SSH di un amministratore di dominio, account locali invariati; rifiuto di un utente di dominio fuori dai gruppi verificato con il controllo PAM di SSSD. | Connessione SSH rifiutata osservata dal vivo; accesso Kerberos (GSSAPI) osservato dal vivo. |
| OCS Inventory, Zabbix | `ROADMAP` | Nessuno. | Vedi la [roadmap](../../ROADMAP.md). |

I risultati marcati `REFERENCE_HOST_TESTED` provengono da build di sviluppo sulla
postazione di riferimento. La restante accettazione su installazione Omarchy pulita li
ripete con il pacchetto rilasciato; non li invalida. Le righe marcate *parziale* sono
state esercitate ma non completamente qualificate. Nessun dettaglio di organizzazione,
dominio, account o rete dell'ambiente di riferimento viene pubblicato. Valuta su una
postazione sacrificabile, con un account amministratore locale e un backup verificato,
prima dell'uso in produzione.
