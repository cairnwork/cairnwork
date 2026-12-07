---------------------------- MODULE Lifecycle ----------------------------
(* One Cairnwork task through intake, runner and recovery, with a crash allowed after
   every durable write. Durable: st (ownership.sqlite), reqB/orphan (requests/*.json),
   jr (journal.sqlite), nv (notary), mark (unswept_attempt). Volatile: pc, outc.
   Write points (cairnwork f5598500):
     IStore  intake_request.py:113-124  request file written, fsync file, fsync dir
     IBind   ownership.py:204           bind COMMIT (BOUND)
     IDrop   intake_request.py:155      duplicate: drop the new request copy
     ISpawn  intake.py:311              runner log O_EXCL (then spawn)
     IFail   intake.py:295              spawn failed: set FAILED
     RJD     pipeline.py:276 (journal.py record COMMIT) DISPATCHED row
     RLD     pipeline.py:281/284        ledger DISPATCHED, or race: FINISHED:<status> row
     RW      pipeline.py:340            WORKER_STARTED row
     RC      pipeline.py:392            CANDIDATE row
     RN      notary.py:273              Core verdict INSERT
     RFin    pipeline.py:295            FINISHED row
     REnd    pipeline.py:297            ledger terminal
     VSettle recovery.py:149/204/209    recovery commit
     VDone   recovery.py:209            second commit after BOUND->DISPATCHED
   Cancel (intake.py:349) and Supersede (takeover.py:58/77) are separate atomic clients. *)
EXTENDS Naturals, Sequences, FiniteSets
CONSTANTS MaxCrash, MaxSubmit
VARIABLES st, reqB, orphan, jr, nv, mark, pc, outc, crashes, subs, recDone
vars == <<st, reqB, orphan, jr, nv, mark, pc, outc, crashes, subs, recDone>>

Statuses == {"BOUND", "DISPATCHED", "COMPLETED", "FAILED", "CANCELLED", "SUPERSEDED"}
T(s) == CASE s = "BOUND" -> {"DISPATCHED", "FAILED", "CANCELLED", "SUPERSEDED"}
          [] s = "DISPATCHED" -> {"COMPLETED", "FAILED"}
          [] s = "FAILED" -> {"SUPERSEDED"}
          [] OTHER -> {}
InFlight == {"BOUND", "DISPATCHED"}
Rows == {"D", "W", "C", "V", "N", "FC", "FF", "FX"}
Has(r) == \E i \in 1..Len(jr) : jr[i] = r
Count(r) == Cardinality({i \in 1..Len(jr) : jr[i] = r})
NoProc == pc \in {"idle", "dead"}
Halt == pc' = "idle"
Fin(s) == IF s = "COMPLETED" THEN "FC" ELSE IF s = "FAILED" THEN "FF" ELSE "FX"

Init == st = "NONE" /\ reqB = "none" /\ orphan = FALSE /\ jr = <<>> /\ nv = "none"
        /\ mark = FALSE /\ pc = "idle" /\ outc = "none" /\ crashes = 0 /\ subs = 0
        /\ recDone = FALSE

\* ---- intake ----
Submit == NoProc /\ subs < MaxSubmit /\ subs' = subs + 1 /\ pc' = "IStore" /\ recDone' = FALSE
          /\ UNCHANGED <<st, reqB, orphan, jr, nv, mark, outc, crashes>>
IStore == pc = "IStore" /\ pc' = "IBind" /\ UNCHANGED <<st, reqB, orphan, jr, nv, mark, outc, crashes, subs, recDone>>
IBind == pc = "IBind" /\
    (IF st = "NONE" THEN st' = "BOUND" /\ reqB' = "whole" /\ pc' = "ISpawn"
                        /\ UNCHANGED <<orphan, jr, nv, mark, outc, crashes, subs, recDone>>
    ELSE pc' = "IDrop" /\ UNCHANGED <<st, reqB, orphan, jr, nv, mark, outc, crashes, subs, recDone>>)
IDrop == pc = "IDrop" /\ Halt /\ UNCHANGED <<st, reqB, orphan, jr, nv, mark, outc, crashes, subs, recDone>>
ISpawnOk == pc = "ISpawn" /\ pc' = "RRead" /\ UNCHANGED <<st, reqB, orphan, jr, nv, mark, outc, crashes, subs, recDone>>
ISpawnErr == pc = "ISpawn" /\ pc' = "IFail" /\ UNCHANGED <<st, reqB, orphan, jr, nv, mark, outc, crashes, subs, recDone>>
IFail == pc = "IFail" /\ Halt /\ st' = (IF "FAILED" \in T(st) THEN "FAILED" ELSE st)
         /\ UNCHANGED <<reqB, orphan, jr, nv, mark, outc, crashes, subs, recDone>>

\* ---- runner (holds the shared run lock) ----
U1 == <<reqB, orphan, nv, mark, crashes, subs, recDone>>
RRead == pc = "RRead" /\ pc' = (IF st = "BOUND" THEN "RJD" ELSE "idle")
         /\ UNCHANGED <<st, jr, outc>> /\ UNCHANGED U1
RJD == pc = "RJD" /\ (IF Has("D") THEN Halt /\ UNCHANGED jr
                    ELSE jr' = Append(jr, "D") /\ pc' = "RLD")
       /\ UNCHANGED <<st, outc>> /\ UNCHANGED U1
RLD == pc = "RLD" /\ (IF st = "BOUND" THEN st' = "DISPATCHED" /\ pc' = "RW" /\ UNCHANGED jr
                    ELSE jr' = Append(jr, "FX") /\ Halt /\ UNCHANGED st)
       /\ UNCHANGED outc /\ UNCHANGED U1
RW == pc = "RW" /\ jr' = Append(jr, "W") /\ UNCHANGED <<st>> /\ UNCHANGED U1
      /\ \/ pc' = "RC" /\ UNCHANGED outc
         \/ pc' = "RFin" /\ outc' = "FAILED"         \* infrastructure exception
RC == pc = "RC" /\ jr' = Append(jr, "C") /\ pc' = "RV" /\ UNCHANGED <<st, outc>> /\ UNCHANGED U1
RV == pc = "RV" /\ jr' = Append(jr, "V") /\ pc' = "RNj" /\ UNCHANGED <<st, outc>> /\ UNCHANGED U1
RNj == pc = "RNj" /\ jr' = Append(jr, "N") /\ pc' = "RN" /\ UNCHANGED <<st, outc>> /\ UNCHANGED U1
RN == pc = "RN" /\ pc' = "RFin" /\ \E v \in {"ver", "nov"} :
        /\ nv' = v
        /\ outc' \in (IF v = "ver" THEN {"COMPLETED", "FAILED"} ELSE {"FAILED"})
      /\ UNCHANGED <<st, jr, reqB, orphan, mark, crashes, subs, recDone>>
RFin == pc = "RFin" /\ jr' = Append(jr, Fin(outc)) /\ pc' = "REnd" /\ UNCHANGED <<st, outc>> /\ UNCHANGED U1
REnd == pc = "REnd" /\ st' = outc /\ Halt /\ outc' = "none" /\ UNCHANGED jr /\ UNCHANGED U1

\* ---- separate clients, atomic ----
Cancel == st = "BOUND" /\ st' = "CANCELLED"
          /\ UNCHANGED <<reqB, orphan, jr, nv, mark, pc, outc, crashes, subs, recDone>>
Supersede == st \in {"BOUND", "FAILED"} /\ \E gone \in BOOLEAN :
    /\ (~mark \/ gone) /\ st' = "SUPERSEDED" /\ mark' = FALSE
    /\ UNCHANGED <<reqB, orphan, jr, nv, pc, outc, crashes, subs, recDone>>

\* ---- crash: every live process dies, durable state stays ----
Crash == ~NoProc /\ crashes < MaxCrash /\ crashes' = crashes + 1 /\ pc' = "dead" /\ outc' = "none"
         /\ orphan' = (orphan \/ pc \in {"IStore", "IBind", "IDrop"})  \* a copy not (yet) bound or dropped
         /\ UNCHANGED <<st, reqB, jr, nv, mark, subs, recDone>>

\* ---- recovery (exclusive run lock: no process alive) ----
Verified == Has("C") /\ ~Has("FF") /\ nv = "ver"
RecStart == NoProc /\ ~recDone /\ pc' = "VSettle"
            /\ UNCHANGED <<st, reqB, orphan, jr, nv, mark, outc, crashes, subs, recDone>>
Done == Halt /\ recDone' = TRUE
VSettle == pc = "VSettle" /\ UNCHANGED <<reqB, orphan, jr, nv, outc, crashes, subs>> /\
    (IF st \notin InFlight THEN (Done /\ UNCHANGED <<st, mark>>)
    ELSE IF jr = <<>> THEN ((IF st = "BOUND" THEN st' = "FAILED" ELSE UNCHANGED st)
                          /\ Done /\ UNCHANGED mark)
    ELSE IF Verified THEN
        (IF st = "BOUND" THEN (st' = "DISPATCHED" /\ pc' = "VDone" /\ UNCHANGED <<mark, recDone>>)
        ELSE (st' = "COMPLETED" /\ Done /\ UNCHANGED mark))
    ELSE (\E alive \in BOOLEAN : st' = "FAILED" /\ mark' = alive /\ Done))
VDone == pc = "VDone" /\ st' = "COMPLETED" /\ Done
         /\ UNCHANGED <<reqB, orphan, jr, nv, mark, outc, crashes, subs>>

Next == Submit \/ IStore \/ IBind \/ IDrop \/ ISpawnOk \/ ISpawnErr \/ IFail
     \/ RRead \/ RJD \/ RLD \/ RW \/ RC \/ RV \/ RNj \/ RN \/ RFin \/ REnd
     \/ Cancel \/ Supersede \/ Crash \/ RecStart \/ VSettle \/ VDone
Spec == Init /\ [][Next]_vars

\* ---- invariants ----
TypeOK == st \in Statuses \cup {"NONE"} /\ nv \in {"none", "ver", "nov"} /\ mark \in BOOLEAN
          /\ \A i \in 1..Len(jr) : jr[i] \in Rows
ReqWhole == st # "NONE" => reqB = "whole"                                  \* SM2-001
JournalFirst == st \in {"DISPATCHED", "COMPLETED"} => Has("D")              \* SM2-002
CompletedVerified == st = "COMPLETED" => (nv = "ver" /\ Has("C") /\ ~Has("FF")) \* SM2-003
OneDispatch == Count("D") <= 1 /\ Count("W") <= 1                          \* SM-013, SM2-004
MarkOnlyFailed == mark => st = "FAILED"                                    \* SM2-005
Settled == (recDone /\ pc = "idle") => st \notin InFlight                  \* SM-008 / SM2-006
NoDispatchedWithoutJournal == st = "DISPATCHED" => jr # <<>>               \* SM-023 precondition
Inv == TypeOK /\ ReqWhole /\ JournalFirst /\ CompletedVerified /\ OneDispatch /\ MarkOnlyFailed
       /\ Settled /\ NoDispatchedWithoutJournal
\* SM-001 under crashes: the ledger only moves along TRANSITIONS
Trans == [][ (st = "NONE" => st' \in {"NONE", "BOUND"}) /\ (st # "NONE" => st' \in {st} \cup T(st)) ]_st
=============================================================================
