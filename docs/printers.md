# Printers

CUPS manages the local print queues. Use Printers in the Control Center to
inspect local status and draft driverless IPP or IPPS queues. The
[synthetic definitions](../templates/printers.example.json) show the naming
and endpoint format. Use names starting with `oe-` and select at most one
default. An administrator reviews each change against ownership, endpoint
and pending job checks.

Printer discovery and queue inspection were exercised on the reference
workstation. Live queue creation, endpoint updates and undo still need
acceptance; use a disposable CUPS environment and exclusive queue administration. Preserve the receipt after
an interruption and reconcile the queue and jobs before trying again.
See [printing administration](administration.md#printing).

## A printer prints pages of code

A network printer added with the generic PostScript driver (`socket://`, `lpd://`) can print the
PostScript itself as text (`%!PS-Adobe-3.0` ...): the printer is not told the language and does not
detect it. Printers → *Printers that print code instead of the document* lists the queues; *Add PJL*
makes CUPS send `@PJL ENTER LANGUAGE = POSTSCRIPT` before each job, *Remove PJL* takes it away. From a
terminal:

```
omarchy-enterprise printers status
sudo omarchy-enterprise printers pjl add QUEUE
sudo omarchy-enterprise printers pjl remove QUEUE
```

The previous driver file is kept in `/var/lib/omarchy-enterprise/printer-ppd/`. Most office printers
(HP, Kyocera, Ricoh, Sharp, Canon, Xerox, Brother) understand PJL; if a printer prints `@PJL` lines,
remove it again.
