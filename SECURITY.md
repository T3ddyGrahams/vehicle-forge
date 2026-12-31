# Security

Use authorized inputs in isolated, offline sessions. Keep private profiles, generated resources, authentication material and logs outside the source tree. Review executable and profile fingerprints before launch.

For a suspected vulnerability, use private vulnerability reporting if enabled. Otherwise contact the maintainer privately to arrange disclosure. Omit exploit details from public issues. Supply the version, affected component, impact and a minimal synthetic reproduction. Never include a game executable, process dump, access key or personal directory. Only the current preview branch receives fixes.

## Handling alpha reports

Preserve the version, filename, file digest and detection name. Stop on a confirmed integrity mismatch. Keep Windows protection enabled. Never publish raw diagnostics, signing material, private configuration, memory dumps or game files. Inspect a sanitized export before sharing it voluntarily.

### Windows download reports

Keep Defender and SmartScreen enabled. Record the detection name, exact file, archive SHA-256, release tag and security intelligence version. Avoid running or restoring a quarantined file while the report is unresolved. Share only redacted details. For suspected false positives the project can use [Microsoft’s submission portal](https://www.microsoft.com/en-us/wdsi/filesubmission) for public distributable files. Never submit games, private projects or saves with a report.
