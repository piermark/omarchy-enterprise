# Installazione e verifica

Il sistema supportato è Omarchy 4.6 o 4.5 (basato su Arch Linux) su
x86_64. La versione 1.2.0 è stata provata su Omarchy 4.6.1 (Hyprland 0.57). Le funzionalità sono state provate durante lo sviluppo su una
workstation Omarchy fisica di riferimento e il pacchetto firmato è stato
installato dal repository pacman firmato in un ambiente Arch pulito; il
collaudo su un'installazione pulita di Omarchy è ancora da completare (vedere
la [matrice di disponibilità](../availability.md)). Per la prova offline servono Bash e Python. Per
l'interfaccia grafica servono PyGObject, GTK 4.8 o superiore e Libadwaita
1.4 o superiore.

Il pacchetto Arch `omarchy-enterprise-1.2.0-8-any.pkg.tar.zst` (versione
Pacman `1.2.0-8`) è firmato con la chiave di rilascio e distribuito dal
repository pacman firmato; il pacchetto facoltativo del Desktop remoto è
`omarchy-enterprise-rdp-1.2.0-1-x86_64.pkg.tar.zst`. Per installarlo a mano, ottenere l'impronta della chiave da un canale fidato separato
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

## Pacchetto precompilato

Il pacchetto firmato `omarchy-enterprise-1.2.0-8-any.pkg.tar.zst` e la sua
`.sig` si scaricano dal [repository pacman firmato](https://piermark.github.io/omarchy-enterprise/);
la [release `v1.2.0`](https://github.com/piermark/omarchy-enterprise/releases/tag/v1.2.0) contiene entrambi i pacchetti con le loro
`.sig`, i sorgenti, la guida e i checksum firmati. Impronta della chiave di firma (Ed25519,
Marco Porro (Omarchy Enterprise)): `CDBB 05E0 13F4 F1E8 BBE8  F000 6E3D 9649 B45A DEC7`. Dopo averla verificata da un canale
indipendente:

```sh
gpg --verify SHA256SUMS.asc SHA256SUMS
sha256sum -c --ignore-missing SHA256SUMS
sudo pacman-key --add omarchy-enterprise-signing-key.asc
sudo pacman-key --lsign-key CDBB05E013F4F1E8BBE8F0006E3D9649B45ADEC7
sudo pacman -U omarchy-enterprise-1.2.0-8-any.pkg.tar.zst
# facoltativo, su una postazione nel dominio:
sudo pacman -U omarchy-enterprise-rdp-1.2.0-1-x86_64.pkg.tar.zst
sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo
```

Avviare **Omarchy Enterprise** dal menu come utente del desktop. Per rimuoverlo:
`sudo pacman -Rns omarchy-enterprise`. Per compilarlo dai sorgenti:
`cd packaging && makepkg --syncdeps`.
