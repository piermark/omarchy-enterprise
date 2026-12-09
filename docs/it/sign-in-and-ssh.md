# Accesso e SSH

Provato su Omarchy 4.6 con una postazione unita a un dominio Active Directory reale.

## Schermata di accesso (Omarchy 4.6)

Omarchy 4.6 ha sostituito SDDM con greetd e una schermata che fa entrare un solo utente locale
preconfigurato. Omarchy Enterprise installa una propria schermata greetd, disegnata con i componenti
di Omarchy (stesso aspetto, tasti e layout di tastiera):

1. Scrivi il nome utente, poi la password.
2. Su una postazione nel dominio il pulsante in alto a sinistra (o Tab sul nome) sceglie dove entra
   un nome semplice: **il dominio** (predefinito) o **questo computer**. I nomi scritti per intero
   (`utente@example.com`, `EXAMPLE\utente`) sono usati così come sono; un nome locale non diventa
   mai un account di dominio, né il contrario.
3. L'accesso passa dal servizio PAM `omarchy-enterprise-login` (stack Active Directory se la
   postazione è nel dominio). SSSD applica i diritti di accesso di AD come per un accesso
   interattivo. Nessun accesso automatico.

Si sceglie da **Control Center → Accesso e SSH → Usa la schermata di accesso Enterprise**, oppure:

```sh
sudo omarchy-enterprise services-apply login-screen enable    # dal prossimo riavvio
sudo omarchy-enterprise services-apply login-screen disable   # torna a SDDM
omarchy-enterprise services-apply login-screen status
```

Se la schermata non funzionasse: passa a una console testuale (Ctrl+Alt+F2), entra con un
amministratore locale, esegui `sudo omarchy-enterprise services-apply login-screen disable` e riavvia.

### Dopo gli aggiornamenti di Omarchy

Omarchy 4.6 sovrascrive `/etc/nsswitch.conf` a ogni aggiornamento e toglie le sorgenti della
directory: gli utenti di dominio sparirebbero. Un hook di pacman di Omarchy Enterprise le rimette
dopo ogni aggiornamento (`/etc/omarchy-enterprise/nsswitch-ad.lines`). La migrazione di Omarchy
alla propria schermata agisce solo se SDDM è attivo, quindi non annulla la schermata Enterprise.

## SSH per gli account di dominio

Gli account locali accedono via SSH come prima. Gli account di dominio sono accettati solo se
appartengono a uno dei gruppi AD scelti, con la password o con un ticket Kerberos (accesso unico dai
computer del dominio, per esempio `ssh -K` o PuTTY con GSSAPI).

**Control Center → Accesso e SSH → SSH per gli account di dominio**: elenca i gruppi come li
chiama SSSD (per esempio `domain admins@example.com`), scegli se accettare i ticket Kerberos, poi
**Applica accesso SSH**. Oppure:

```sh
sudo omarchy-enterprise services-apply ssh enable --group "domain admins@example.com"
sudo omarchy-enterprise services-apply ssh enable --group "linux admins@example.com" --no-kerberos
sudo omarchy-enterprise services-apply ssh disable
omarchy-enterprise services-apply ssh status
```

Cosa modifica (ogni file viene salvato e controllato; se `sshd -t` fallisce si torna indietro):
`/etc/pam.d/sshd` (stack Active Directory con regola sui gruppi per i soli utenti di dominio),
`/etc/ssh/sshd_config.d/50-omarchy-enterprise.conf` (GSSAPI) e `/etc/krb5.conf` (plugin localauth di
SSSD). sshd viene ricaricato: le sessioni SSH aperte restano.

## Enterprise Guard

Guard sorveglia questi file (e le impostazioni del Desktop remoto) e segnala ogni modifica:
`/etc/greetd/config.toml`, `/etc/pam.d/omarchy-enterprise-login`, `/etc/pam.d/sshd`, il drop-in di sshd,
`/etc/sssd/conf.d/50-omarchy-enterprise-login.conf`, `/etc/omarchy-enterprise/login-screen.conf`,
`/etc/omarchy-enterprise/nsswitch-ad.lines` e `/etc/oe-rdp/oe-rdp.toml`. Dopo una
modifica voluta, registrala con `sudo omarchy-enterprise-guard backup`.
