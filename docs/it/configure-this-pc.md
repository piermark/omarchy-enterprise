# Configura questo PC

**Centro di controllo → Configura questo PC** unisce un PC al dominio Active Directory e lo rende
uguale alla postazione di riferimento, in otto passi: profilo, dominio, amministratori, schermata di
accesso, Desktop remoto, SSH, proxy, riepilogo. Basta un'autorizzazione da amministratore.

## Profilo di postazione

Sulla postazione di riferimento, *Esporta il profilo di questa postazione* salva
`~/omarchy-enterprise-workstation.toml`: dominio, controller preferiti, gruppi amministratori,
schermata di accesso, Desktop remoto, SSH e proxy. Non contiene password né dati del singolo PC
(nome, indirizzo). Sul PC nuovo, *Importa un profilo di postazione* compila tutti i passi.

Da terminale:

```
sudo omarchy-enterprise workstation export --output ws.toml     # postazione di riferimento
sudo omarchy-enterprise workstation apply --profile ws.toml --account admin.utente   # PC nuovo
omarchy-enterprise workstation status
```

## Unione al dominio

- Servono: pacchetti samba, sssd, krb5; orologio sincronizzato; DNS che trova i controller di dominio.
- L'account deve poter unire computer al dominio. La password viene chiesta una volta, usata da
  `kinit` per un ticket Kerberos privato e mai salvata; il ticket viene cancellato dopo l'unione.
- Samba unisce il PC come membro (`net ads join`, UO facoltativa), aggiunge i nomi di servizio del
  Desktop remoto (`TERMSRV/nome`), registra il PC nel DNS e scrive `/etc/krb5.keytab`; poi SSSD, gli
  stack PAM di AD e nsswitch. Se l'unione fallisce, i file del dominio scritti per l'unione vengono
  ripristinati.
- Un PC già nel dominio mantiene la relazione di trust: l'unione viene saltata e si applicano gli altri passi.
- *Desktop remoto in entrata (RDP)* installa `omarchy-enterprise-rdp` se manca. Un PC che ha già le impostazioni del
  Desktop remoto le mantiene, anche riapplicando un profilo; disattivarlo rimuove il pacchetto
  ([dettagli](remote-desktop.md#lopzione-desktop-remoto-in-entrata-rdp)).
- Chi può accedere lo decidono i Criteri di gruppo (controllo d'accesso GPO di SSSD), come in Windows.
