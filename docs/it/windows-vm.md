# Lanciatore della VM Windows

`omarchy-enterprise-windows` apre una macchina virtuale Windows che gira in un container Docker
([dockur/windows](https://github.com/dockur/windows)) con la porta RDP pubblicata su localhost.

- Se la VM è spenta, il lanciatore la avvia (`omarchy-enterprise-windows-start.service`) e attende che sia pronta.
  La unit resta attiva finché Windows è acceso: allo spegnimento o al riavvio della postazione Windows riceve
  uno spegnimento ordinato e ha fino a 120 s per chiudersi prima che Docker si fermi.
  Una regola polkit consente a **ogni utente seduto alla postazione** (locale o di dominio) di avviare o
  spegnere quella VM; non concede altro (nessun gruppo docker, nessun'altra unit).
- Gli **utenti di dominio** entrano nella VM con **lo stesso account** usato su Omarchy (`utente@dominio`, per qualsiasi
  dominio; con `DOMAIN_NETBIOS` diventa `NETBIOS\utente`), come su un PC Windows nel dominio; la VM deve essere
  unita al dominio (`DOMAIN_LOGIN=yes`, predefinito).
- La prima volta ogni utente inserisce la password (gli utenti locali anche l'account Windows; viene proposto il
  nome utente Linux).
  La password resta nel portachiavi dell'utente (libsecret) e non passa mai sulla riga di comando.
- Gli errori sono segnalati con notifiche.

## Configurazione

```sh
sudo install -Dm644 /usr/share/omarchy-enterprise/windows-vm.conf.example /etc/omarchy-enterprise/windows-vm.conf
sudoedit /etc/omarchy-enterprise/windows-vm.conf     # nome del container, impronta del certificato
```

Tieni la porta RDP della VM legata a `127.0.0.1`. Imposta `CERT_FINGERPRINT` con l'impronta SHA-256 del
certificato RDP della VM; se è vuota FreeRDP si fida del certificato al primo uso.

## Uso

| Comando | Effetto |
|---|---|
| `omarchy-enterprise-windows` (voce di menu **Windows**) | avvia la VM se serve e si collega |
| `omarchy-enterprise-windows --stop` | spegne la VM |
| `omarchy-enterprise-windows --forget-password` | dimentica account e password Windows di questo utente |

Windows 11 consente una sola sessione remota interattiva: se si collega un secondo utente, il primo viene scollegato.
