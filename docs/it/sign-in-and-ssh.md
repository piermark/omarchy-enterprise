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
sudo omarchy-enterprise services-apply ssh disable
omarchy-enterprise services-apply ssh status
```

Cosa modifica (ogni file viene salvato e controllato; se `sshd -t` fallisce si torna indietro):
`/etc/pam.d/sshd` (stack Active Directory con regola sui gruppi per i soli utenti di dominio),
`/etc/ssh/sshd_config.d/50-omarchy-enterprise.conf` (GSSAPI) e `/etc/krb5.conf` (plugin localauth di
SSSD). sshd viene ricaricato: le sessioni SSH aperte restano.

## Schermi che si riaccendono sulla schermata di blocco

Alcuni monitor, spesso in HDMI, si scollegano pochi secondi dopo lo spegnimento dello schermo e tornano
accesi. Sulla schermata di blocco, che spegne gli schermi dopo pochi secondi, si spengono e si
riaccendono di continuo. In Accesso e SSH → *Schermi che si riaccendono sulla schermata di blocco*,
*Prova i monitor* spegne gli schermi per circa 20 secondi (non toccare mouse e tastiera) e mostra quali
monitor si sono scollegati; *Tieni collegato* aggiunge `video=<connettore>:e` ai parametri del kernel
tramite Omarchy (`omarchy-boot-cmdline`), così il monitor in standby non risulta più scollegato. Vale
dal prossimo riavvio; *Rilascia* lo toglie. Da terminale:

```
omarchy-enterprise monitors test
sudo omarchy-enterprise monitors hold HDMI-A-1
sudo omarchy-enterprise monitors release HDMI-A-1
```

Un connettore tenuto collegato resta uno schermo per Omarchy anche se il monitor viene staccato:
rilascialo prima di spostare il PC su una scrivania senza quel monitor.

## Enterprise Guard

Guard sorveglia questi file (e le impostazioni del Desktop remoto) e segnala ogni modifica. Dopo una
modifica voluta, registrala con `sudo omarchy-enterprise-guard backup`. Dopo un aggiornamento di
`omarchy-enterprise` non serve: i file identici a quelli del pacchetto installato compaiono come `[PACKAGE]` e
vengono registrati da soli (la baseline precedente resta).
