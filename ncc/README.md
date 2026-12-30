# NCC – NAS Control Center 0.3.2

Dritter Entwicklungsschritt für Home Assistant OS auf dem Raspberry Pi 5 (ARM64; AMD64
als zusätzliche Zielarchitektur). Baut auf dem erfolgreichen Nur-Lese-Test von NCC 0.2.0 auf.
Passive Block-I/O-Diagnose und getrennte Standby-Beobachtung ergänzen die SMART-Überwachung.
Keine SMB-/FTP-Freigaben, keine produktiven Schreibzugriffe und keine Backups.

- Bestätigte EXT4-Nur-Lese-Mounts mit echtem freien Speicherplatz.
- SMART-Überwachung via USB-SATA: Selbstbewertung, Temperatur, Betriebsstunden, ersetzte,
  schwebende und nicht korrigierbare Sektoren.
- Separate Abfrage des ATA-Energiezustands, Standby-freundliche Intervalle, Messzeitpunkte.
- Passive Kernel-Zähler für beide HDDs; Messbasis nach Timer-ACK, keine zusätzlichen ATA-Abfragen.
- Optionaler, zunächst deaktivierter ATA-Standby-Timer (30 Minuten Standard).
- Root-geschützte Messdaten und getrennte Hardwareprozesse; HTTP weiterhin ohne Capabilities.
- Keine automatische Reparatur, keine Formatierung, keine SMART-Selbsttests.

Vor Installation DOCS.md lesen. 0.3.2 ist ein Hardwaretest, keine Produktivfreigabe.
