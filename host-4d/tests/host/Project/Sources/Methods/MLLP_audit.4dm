//%attributes = {"invisible":false,"preemptive":"capable"}
// MLLP_audit — structured audit log entry.
//
// Writes to stderr (or a log sink) without ever including PHI.
// $context   — brief operation label
// $summary   — human-readable note (must not contain HL7 payload content)
// $metadata  — additional structured fields (must not contain PHI)
//
// Never log $metadata.hl7.raw or any patient-identifying fields.

#DECLARE($context : Text; $summary : Text; $metadata : Object)

var $entry : Object
$entry:=New object(\
	"ts"; String(Current date; ISO date GMT; Current time); \
	"context"; $context; \
	"summary"; $summary; \
	"epoch"; String($metadata.epoch); \
	"connectionId"; String($metadata.connectionId); \
	"messageType"; String($metadata.hl7.messageType); \
	"controlId"; String($metadata.hl7.controlId))

// Write to 4D diagnostic log (or replace with your preferred sink).
// LOG EVENT does not write to stdout.
LOG EVENT(Into current log file; JSON Stringify($entry); wk info; "MLLP")
