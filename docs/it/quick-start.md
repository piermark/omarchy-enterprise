# Guida rapida

Usare un ambiente di prova sacrificabile e un account senza privilegi
amministrativi. Scaricare l'archivio sorgente `omarchy-enterprise-1.0.0-source.tar.gz` dalla
[release `v1.0.0`](https://github.com/piermark/omarchy-enterprise/releases/tag/v1.0.0) e decomprimerlo, poi eseguire dalla directory estratta
`omarchy-enterprise-1.0.0`:

```sh
sha256sum -c SOURCE-SHA256SUMS
stage=$(mktemp -d)
./install.sh --root "$stage" --profile standalone --dry-run
```

Il profilo Standalone consente di esaminare le modifiche previste in una
directory privata senza iscrivere il computer al dominio o avviare servizi.
Consultare [l'installazione](installation.md) e la
[guida rapida in inglese](../quick-start.md).
