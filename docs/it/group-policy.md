# Criteri di gruppo

I PC Omarchy nel dominio prendono le impostazioni Omarchy Enterprise dai Criteri di gruppo, come i PC Windows.

## Nel dominio (una volta)

1. Copia `/usr/share/omarchy-enterprise/group-policy/OmarchyEnterprise.admx` nell'archivio centrale,
   `\\example.com\SYSVOL\example.com\Policies\PolicyDefinitions`, e i due file `OmarchyEnterprise.adml`
   nelle sue cartelle `en-US` e `it-IT`.
2. In Gestione Criteri di gruppo crea o modifica un oggetto Criteri di gruppo collegato all'UO dei PC Omarchy:
   **Configurazione computer > Criteri > Modelli amministrativi > Omarchy Enterprise**.

| Criterio | Effetto sul PC Omarchy |
|---|---|
| Desktop remoto | attivo/disattivo; gruppi AD consentiti; desktop separato per utente; numero massimo di sessioni; timeout; accesso per IP |
| SSH per gli account di dominio | attivo/disattivo; gruppi AD consentiti; ticket Kerberos |
| Server proxy | attivo/disattivo; host, porta, eccezioni (tutti gli account, dal prossimo accesso) |
| Firewall: reti autorizzate al Desktop remoto | regole ufw per 3389/tcp da queste reti |
| Amministratori del PC | gruppi AD che usano sudo e le richieste da amministratore |
| Usa la schermata di accesso Enterprise | schermata Enterprise o SDDM, dal prossimo riavvio |

*Non configurato* lascia l'impostazione del PC (Centro di controllo). Un nome di gruppo senza `@` è del
dominio del PC.

## Sul PC

- `sudo omarchy-enterprise gpupdate` applica subito; `--dry-run` mostra cosa cambierebbe.
- `omarchy-enterprise gpresult` mostra gli oggetti Criteri di gruppo e le impostazioni dell'ultimo aggiornamento.
- **Centro di controllo → Criteri di gruppo**: lo stesso, più l'aggiornamento automatico ogni 90 minuti
  (timer systemd `omarchy-enterprise-gpupdate.timer`).

Il PC legge l'elenco degli oggetti Criteri di gruppo con il proprio account computer (collegamenti di sito,
dominio e UO, collegamenti imposti, blocco dell'ereditarietà, filtro di sicurezza) e li copia da SYSVOL con
la firma SMB. Ogni impostazione viene applicata solo se è diversa da quella del PC, così un aggiornamento non
riavvia servizi inutilmente. Un criterio non più configurato lascia l'ultimo valore, tranne le regole firewall
create dai Criteri di gruppo, che vengono rimosse. Configurazione utente e criteri Windows vengono ignorati.
