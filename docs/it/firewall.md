# Firewall

**Centro di controllo → Firewall** gestisce ufw, il firewall di Omarchy.

- La pagina legge le regole dai file di ufw, senza password: stato, criterio per le altre connessioni
  in entrata, ogni regola con origine, destinazione e commento.
- **Consenti l'accesso**: Desktop remoto (3389/tcp), SSH (22/tcp) o un'altra porta o intervallo (tcp,
  udp o entrambi), da un indirizzo o una rete (vuoto = qualsiasi computer), facoltativamente verso un
  indirizzo di questo PC. Le regole aggiunte da qui hanno il commento `omarchy-enterprise: <servizio>`.
- Il cestino accanto a una regola la elimina in base alla sua specifica esatta (non al numero).
  Eliminare la regola del servizio con cui sei collegato può far cadere la connessione: la pagina lo chiede prima.
- **Attiva / Disattiva il firewall**.

Ogni modifica chiede l'autorizzazione di un amministratore ed esegue `ufw` come root
(`omarchy-enterprise services-apply firewall allow|delete|enable|disable|status`). Le regole con
profili applicativi vengono mostrate ma si modificano con `ufw`.

Esempio, Desktop remoto per la rete dell'ufficio:

```
sudo omarchy-enterprise services-apply firewall allow --service rdp --from 192.0.2.0/24 --to 192.0.2.5
```
