// Component A starter rules for YARA-X (stage 03 Scan).
// A match means the file is quarantined with SECURITY_BLOCKED. A clean scan only means none of these
// rules matched; it is not proof that a file is safe. Add a rule with a test file that triggers it.

rule eicar_test_file {
  meta:
    description = "The standard antivirus test marker"
  strings:
    $a = "EICAR-STANDARD-ANTIVIRUS-TEST-FILE"
  condition:
    $a
}

rule embedded_windows_executable {
  meta:
    description = "A Windows program hidden inside a document"
  strings:
    $mz = "MZ"
    $stub = "This program cannot be run in DOS mode"
  condition:
    $mz and $stub
}
