# NCC – NAS Control Center

Privates Entwicklungsrepository für ein schlankes NAS-Add-on für Home Assistant OS
auf dem Raspberry Pi 5. Aktueller Ausgangsstand: **0.3.2** (Hardware-Testversion).
Die Versionsnummer des Add-ons wird in [ncc/config.yaml](ncc/config.yaml) gepflegt.

## Stand und Sicherheit

- Zwei separat lesbare, per USB angeschlossene EXT4-Datenträger (Produktiv-HDD und Backup-HDD).
- Bestätigte, private Nur-Lese-Mounts, freier Speicherplatz und getrennte SMART-/Power-Überwachung.
- Passive Block-I/O-Zähler und Standby-Beobachtung ohne zusätzliche Festplattenkommandos.
- SMB, FTP, Backup-Läufe und eine produktive Schreibfreigabe sind noch nicht implementiert.
- Der Betrieb bleibt lokal; GitHub wird ausschließlich für Entwicklung, Tests und Bereitstellung verwendet.
- Keine automatische Installation auf dem Raspberry Pi. Hardwaretests und Freigabe bleiben manuell.

## Entwicklung

| Pfad | Inhalt |
|---|---|
| [ncc/](ncc/) | Vollständiger Home-Assistant-Add-on-Ordner |
| [ncc/DOCS.md](ncc/DOCS.md) | Installation und Testablauf |
| [ncc/DESIGN.md](ncc/DESIGN.md) | Architektur, Sicherheit und nächste Meilensteine |
| [ncc/CHANGELOG.md](ncc/CHANGELOG.md) | Versionshistorie |
| [ncc/tests/](ncc/tests/) | Automatisierte Tests |
| [vorschau/](vorschau/) | Statische simulierte Statusseiten |

Lokaler Test (Python 3.12 unter Linux empfohlen):

```bash
python3 -m unittest discover -s ncc/tests -v
```

Der geplante CI-Workflow baut das Add-on-Image für AMD64, führt die Tests im Image
aus, prüft die Syntax der installierten smartctl-Version ohne Geräteargument und
erzeugt bei Erfolg ein manuell herunterladbares ZIP-Build-Artefakt.
Ein CI-Erfolg ist kein Ersatz für den HAOS-/ARM64-Hardwaretest.

Neue Entwicklungen erfolgen auf Arbeitsbranches mit Pull Request, Prüfung und
Versionshistorie. Die Version auf main wird erst nach Prüfung der Änderungen aktualisiert.
Für die Hardwaretestphase kann das ZIP im Actions-Bereich bei erfolgreichem Lauf
heruntergeladen werden; siehe [START_HIER.txt](START_HIER.txt).

Die Repository-Struktur ist für ein späteres HA-Add-on-Repository vorbereitet.
Da das Repository privat ist, muss der sichere Zugriff des Supervisors separat
geklärt werden. Bis dahin wird wie bisher das lokale Add-on manuell aktualisiert.

Keine echten Diagnosedateien, Zugangsdaten, Festplatteninhalte, Benutzerkonten
oder sonstige private Gerätedaten in diesem Repository speichern.
