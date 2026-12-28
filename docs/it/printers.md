# Stampanti

CUPS gestisce le code di stampa locali. Usa Stampanti nel Control Center per ispezionare
lo stato locale e preparare bozze di code IPP o IPPS driverless. Le
[definizioni sintetiche](../../templates/printers.example.json) mostrano il formato di
nomi ed endpoint. Usa nomi che iniziano con `oe-` e seleziona al massimo una stampante
predefinita. Un amministratore verifica ogni modifica rispetto ai controlli di proprietà,
endpoint e lavori in sospeso.

La scoperta delle stampanti e l'ispezione delle code sono state provate sulla postazione
di riferimento. Creazione code dal vivo, aggiornamento endpoint e annullamento richiedono
ancora accettazione; usa un ambiente CUPS sacrificabile e amministrazione esclusiva delle
code. Preserva la ricevuta dopo un'interruzione e riconcilia coda e lavori prima di
riprovare. Vedi [amministrazione stampa](administration.md#stampa).

## Una stampante stampa pagine di codice

Una stampante di rete aggiunta con il driver PostScript generico (`socket://`, `lpd://`) può stampare
il PostScript stesso come testo (`%!PS-Adobe-3.0` ...): la stampante non riceve la lingua e non la
riconosce da sola. Stampanti → *Stampanti che stampano codice invece del documento* elenca le code;
*Aggiungi PJL* fa inviare da CUPS `@PJL ENTER LANGUAGE = POSTSCRIPT` prima di ogni lavoro, *Togli PJL*
lo toglie. Da terminale:

```
omarchy-enterprise printers status
sudo omarchy-enterprise printers pjl add CODA
sudo omarchy-enterprise printers pjl remove CODA
```

Il driver precedente resta in `/var/lib/omarchy-enterprise/printer-ppd/`. Quasi tutte le stampanti da
ufficio (HP, Kyocera, Ricoh, Sharp, Canon, Xerox, Brother) capiscono PJL; se una stampa righe `@PJL`,
toglilo di nuovo.
