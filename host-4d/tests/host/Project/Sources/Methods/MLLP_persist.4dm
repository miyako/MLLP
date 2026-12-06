//%attributes = {"invisible":false,"preemptive":"capable"}
// MLLP_persist — durably stores one inbound HL7 message.
//
// Returns True on success, False on any error.
// This is a template: replace the implementation with your actual table/ORM logic.
//
// Threading: runs on MLLP.callbacks.<epoch>; preemptive-safe.
// Use a transaction or an ACID datastore operation.

#DECLARE($id : Text; $controlId : Text; $messageType : Text; $raw : Text; $envelope : Object)->$ok : Boolean

$ok:=False

// Idempotency guard: reject duplicate control IDs from the same sending application.
// The CLI may deliver the same message more than once after a timeout or restart.
var $sendingApp : Text
$sendingApp:=String($envelope.hl7.segments[0].fields[2])  // MSH-3

// In a real implementation you would query your table here:
//   If (ds.HL7_Messages.query("controlId = :1 AND sendingApp = :2"; $controlId; $sendingApp).length > 0)
//       $ok:=True  // idempotent: already stored
//       return
//   End if

// Persist using ORDA or classic record operations.
// Example with ORDA:
//   var $entity : cs.HL7_MessagesEntity
//   $entity:=ds.HL7_Messages.new()
//   $entity.messageId:=$id
//   $entity.controlId:=$controlId
//   $entity.messageType:=$messageType
//   $entity.sendingApp:=$sendingApp
//   $entity.raw:=$raw
//   $entity.receivedAt:=String(Current date; ISO date GMT; Current time)
//   $entity.connectionId:=String($envelope.connectionId)
//   $entity.peer:=String($envelope.transport.peer)
//   var $status : Object
//   $status:=$entity.save()
//   $ok:=($status.success=True)

// Placeholder: always succeeds in the test host.
$ok:=True
