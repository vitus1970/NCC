# NCC – NAS Control Center 0.4.2

Experimenteller Sicherungsbetrieb für Home Assistant OS (Raspberry Pi 5/ARM64 und AMD64).
Standardmäßig bleibt die bisherige Nur-Lese-Hardwarediagnose aktiv, ohne Sicherungs-Schreibzugriff.

- Zwei identifizierte USB-EXT4-HDDs, private Mounts, Speicherplatz, SMART und Standby.
- Optionaler, standardmäßig deaktivierter lokaler Rsync-Sicherungstest. Quelle bleibt **immer** read-only;
  ausschließlich die bestätigte Backup-HDD wird für den Lauf vorübergehend RW eingebunden.
- Neuer vollständiger Sicherungsstand pro erfolgreichem Lauf; unveränderte Dateien können per Hardlink
  wiederverwendet werden. Frühere Stände bleiben erhalten; keine automatische Löschung.
- SHA-256-Vergleich des gesamten Datei-/Verzeichnisbestands, synchronisierte Veröffentlichung.
- Manuelle Sicherungsaufträge per Kennwort im Webinterface oder Sicherungsnummer; optionaler Stundenplan.
- Lokale Zeitanzeige, separater Testdatei-Lauf mit zwei Generationen, Ergebnisstatistik.
- Wiederherstellungstest ausschließlich synthetischer Testgenerationen (beide HDDs RO),
  simulierte Sperrlogikprüfung und passive Festplattenaustausch-Planung.
- Benutzerstatus bleibt nur lesbar; kein SMB/FTP, keine echte produktive Freigabe.
- Kein Formatieren, Reparieren, Wiederherstellen echter Nutzdaten, Host-Konfigurieren oder automatischer Festplattentausch.

Vor Aktivierung unbedingt DOCS.md lesen. 0.4.2 ist ein Testmeilenstein, keine produktive Datensicherungsgarantie.
