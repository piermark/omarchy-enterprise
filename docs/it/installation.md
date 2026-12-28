# Installazione e verifica

Il sistema supportato è Omarchy 4.6 o 4.5 (basato su Arch Linux) su
x86_64. La versione 1.3.0 si basa sulla 1.2.4, provata su Omarchy 4.6.1 (Hyprland 0.57). Le funzionalità sono state provate durante lo sviluppo su una
workstation Omarchy fisica di riferimento e il pacchetto firmato è stato
installato dal repository pacman firmato in un ambiente Arch pulito; il
collaudo su un'installazione pulita di Omarchy è ancora da completare (vedere
la [matrice di disponibilità](../availability.md)). Per la prova offline servono Bash e Python. Per
l'interfaccia grafica servono PyGObject, GTK 4.8 o superiore e Libadwaita
1.4 o superiore.

Il pacchetto Arch `omarchy-enterprise-0.5.0-1-any.pkg.tar.zst` (versione
Pacman `0.5.0-1`) è firmato con la chiave di rilascio e distribuito dal
repository pacman firmato. Per installarlo a mano, ottenere l'impronta della chiave da un canale fidato separato
e verificare sia la firma sia gli hash. Seguire la
[procedura completa in inglese](../installation.md).
Mantenere un account amministrativo locale e un backup verificato.

## Installazione semplice (repository pacman firmato)

Il metodo più semplice su Omarchy è il repository pacman firmato
`[omarchy-enterprise]`. Configurazione una tantum:

```sh
curl -fsSLO https://piermark.github.io/omarchy-enterprise/omarchy-enterprise-signing-key.asc
gpg --show-keys --with-fingerprint omarchy-enterprise-signing-key.asc
sudo pacman-key --add omarchy-enterprise-signing-key.asc
sudo pacman-key --lsign-key CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7
printf '\n[omarchy-enterprise]\nSigLevel = Required DatabaseRequired\nServer = https://piermark.github.io/omarchy-enterprise/$arch\n' \
  | sudo tee -a /etc/pacman.conf
sudo pacman -Syu omarchy-enterprise
```

L'impronta deve essere `CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7`.
Gli aggiornamenti arrivano con `sudo pacman -Syu`.

## Pacchetti per Active Directory (facoltativi)

`samba`, `sssd`, `krb5` e `smbclient` sono dipendenze facoltative, non installate con `omarchy-enterprise`. Il
**profilo Standalone non ne ha bisogno**: installali solo su una postazione che entrerà in un dominio Active
Directory o userà gli strumenti di dominio. Prima dell'unione al dominio la configurazione controlla i comandi `net`
e `testparm` (Samba), `kinit` (krb5), `sssctl` (SSSD) e `visudo` (sudo, di solito già presente); i Criteri di gruppo
e i controlli SMB usano anche `smbclient`. Installali con:

```sh
sudo pacman -S --needed samba sssd krb5 smbclient
```

Per la diagnosi DNS di Active Directory installa anche `bind` (`dig`, `nslookup`). Le altre dipendenze facoltative
sono elencate da `pacman -Qi omarchy-enterprise`.

## Pacchetto precompilato

Il pacchetto firmato `omarchy-enterprise-0.5.0-1-any.pkg.tar.zst` e la sua
`.sig` si scaricano dal [repository pacman firmato](https://piermark.github.io/omarchy-enterprise/x86_64/);
la release `v0.5.0` contiene sorgenti, guida e checksum firmati. Impronta della chiave di firma (Ed25519,
Marco Porro (Omarchy Enterprise)): `CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7`. Dopo averla verificata da un canale
indipendente:

```sh
gpg --verify SHA256SUMS.asc SHA256SUMS
sha256sum -c --ignore-missing SHA256SUMS
sudo pacman-key --add omarchy-enterprise-signing-key.asc
sudo pacman-key --lsign-key CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7
sudo pacman -U omarchy-enterprise-0.5.0-1-any.pkg.tar.zst
```

Avviare **Omarchy Enterprise** dal menu come utente del desktop. Per rimuoverlo:
`sudo pacman -Rns omarchy-enterprise`. Per compilarlo dai sorgenti:
`cd packaging && makepkg --syncdeps`.
