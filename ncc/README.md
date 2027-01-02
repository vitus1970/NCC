# NCC – NAS Control Center 0.5.0

Experimenteller NAS- und Sicherungsbetrieb für HAOS (ARM64/AMD64). Standardmäßig
bleiben Diagnose und Nur-Lese-Mounts unverändert; SMB ist deaktiviert.

- Zwei identifizierte USB-EXT4-HDDs, private Mounts, Speicherplatz, SMART und Standby.
- Optionaler, verschlüsselter SMB3-Dienst mit festem Benutzer `nccshare`, eigenem
  Kennwort und Freigabe `NCC` ausschließlich für den Ordner `NCC_Data`.
- Schreibtest separat aktivierbar, nur nach erfolgreicher echter Nutzdatensicherung,
  bestätigter Backup-Identität, SMART und Speicherplatz. Die kritische Produktiv-HDD
  kann ausschließlich mittels ihrer UUID und des bekannten einen schwebenden Sektors
  für wertlose Testdaten freigegeben werden. Keine Backup-SMART-Ausnahme.
- Bei Fehler: aktive SMB-Sitzungen schließen; Freigabe nur RO, soweit Mounts sicher
  bleiben; bei Identitäts-/Mountfehler Dienst komplett stoppen. Neue verifizierte
  Nutzdatensicherung erforderlich. Passive Prüfungen verwenden keine HDD-Befehle.
- Quelle während jeder Sicherung RO, Backup nur während der Sicherung RW.
  Rsync-Snapshots mit SHA-256, ältere Generationen bleiben erhalten.
- Wiederherstellungstest synthetischer Testgenerationen, simulierte Sperrlogik und
  passive Austauschplanung weiterhin verfügbar.
- Kein FTP, keine Mehrbenutzerverwaltung, keine automatische Migration oder Formatierung.

Vor Aktivierung DOCS.md lesen. 0.5.0 ist ein Entwicklungsmeilenstein, kein RAID1
und keine produktive Datensicherungsgarantie.
