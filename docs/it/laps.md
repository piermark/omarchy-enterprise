# LAPS

I PC Omarchy nel dominio usano il criterio **Microsoft LAPS** del dominio, come i PC Windows: la password
dell'amministratore locale (`root`) viene cambiata periodicamente e conservata in Active Directory,
nell'attributo `ms-Mcs-AdmPwd` dell'oggetto computer.

- **Impostazioni**: la stessa GPO LAPS dei PC Windows (Configurazione computer > Modelli amministrativi > LAPS):
  *Abilita gestione password amministratore locale*, *Impostazioni password* (complessità, lunghezza, durata),
  *Non consentire una scadenza più lunga di quella richiesta dal criterio*, *Nome dell'account amministratore
  da gestire* (usato se l'account esiste sul PC, altrimenti `root`).
- **Quando**: a ogni aggiornamento dei Criteri di gruppo (`omarchy-enterprise gpupdate`, ogni 90 minuti con
  l'aggiornamento automatico). La password cambia alla scadenza, quando un amministratore azzera la scadenza
  (LAPS UI, `Reset-AdmPwdPassword`) o con **Centro di controllo → Criteri di gruppo → Cambia la password ora**
  (`sudo omarchy-enterprise gpupdate --laps-reset`).
- **Ordine**: la nuova password viene scritta prima in Active Directory (LDAP cifrato con Kerberos, account
  computer), poi impostata sul PC con `chpasswd`. Se la modifica locale fallisce, la scadenza in AD viene messa
  ad adesso e il prossimo aggiornamento riprova. La password non viene mai registrata, mostrata o scritta su
  disco sul PC.
- **Lettura**: con i soliti strumenti (LAPS UI, `Get-AdmPwdPassword`, la scheda LAPS di Utenti e computer di
  Active Directory) o con la console AD di Omarchy, da chi è autorizzato dal dominio.
- **Requisito**: il computer deve poter scrivere la propria password: la sua UO deve avere
  `Set-AdmPwdComputerSelfPermission -OrgUnit "<UO>"` (già fatto sulle UO dei PC Windows con LAPS). I computer
  rimasti nel contenitore predefinito `CN=Computers` di solito non ce l'hanno: vanno spostati.
  Fino ad allora LAPS mostra *In attesa del permesso del dominio* e non cambia nulla.

SSH con password per `root` resta disattivato (predefinito di sshd): la password LAPS serve per la console.
Windows LAPS (quello nuovo, attributi `msLAPS-*`) non è ancora supportato.
