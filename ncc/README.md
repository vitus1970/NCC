# NCC – NAS Control Center 0.3.5

Dritter Entwicklungsschritt für Home Assistant OS auf dem Raspberry Pi 5 (ARM64; AMD64
als zusätzliche Zielarchitektur). Baut auf dem erfolgreichen Nur-Lese-Test von NCC 0.2.0 auf.
Optionaler, einmaliger, abgesicherter Direkt-Standby-Test für die Backup-HDD ergänzt die passive I/O-Diagnose. Standardmäßig deaktiviert.
Keine SMB-/FTP-Freigaben, keine produktiven Schreibzugriffe und keine Backups.

- Bestätigte EXT4-Nur-Lese-Mounts mit echtem freien Speicherplatz.
- SMART-Überwachung via USB-SATA: Selbstbewertung, Temperatur, Betriebsstunden, ersetzte,
  schwebende und nicht korrigierbare Sektoren.
- Separate Abfrage des ATA-Energiezustands je Rolle (24 h Standard), geplante Abfragezeiten, Protokollierung aktiver Zugriffe.
- Passive Block-I/O- und optionale SCSI-Kernel-Zähler für beide HDDs alle 5 min; keine zusätzlichen ATA-Abfragen.
- Korrigierter Startzeitpunkt der SMART-Abfrage, Admin-Anzeige der udev-ATA-Metadaten
  und Hinweis auf wiederholte SCSI-Anforderungen außerhalb eigener Befehlsfenster.
- Optionaler, zunächst deaktivierter ATA-Standby-Timer (30 Minuten Standard).
- Einmaltest nur mit expliziter Testnummer, aktueller SMART-Gesundheit und ruhigem I/O-Fenster; nach Versuch konfigurierbar 1–24 h ohne Backup-ATA-Abfrage (Standard 12 h).
- Root-geschützte Messdaten und getrennte Hardwareprozesse; HTTP weiterhin ohne Capabilities.
- Keine automatische Reparatur, keine Formatierung, keine SMART-Selbsttests.

Vor Installation DOCS.md lesen. 0.3.5 ist ein Hardwaretest, keine Produktivfreigabe.
