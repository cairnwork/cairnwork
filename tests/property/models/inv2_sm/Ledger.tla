------------------------------ MODULE Ledger ------------------------------
(* OwnershipLedger (ownership.py) with marks (unswept.py). Every operation is one SQLite
   transaction (BEGIN IMMEDIATE .. COMMIT, ownership.py:194/204, 291/311; WAL,
   synchronous=FULL, ownership.py:161/174), so a crash at any point leaves the state of
   before or after the COMMIT: the crash is a stutter here, and the WAL torn-tail test in
   test_inv2_sm_ledger.py checks that atomicity on the real files. *)
EXTENDS Naturals, FiniteSets
CONSTANTS Keys, Cards, Reqs, Owners
VARIABLES rows, mark
vars == <<rows, mark>>
Statuses == {"BOUND", "DISPATCHED", "COMPLETED", "FAILED", "CANCELLED", "SUPERSEDED"}
T(s) == CASE s = "BOUND" -> {"DISPATCHED", "FAILED", "CANCELLED", "SUPERSEDED"}
          [] s = "DISPATCHED" -> {"COMPLETED", "FAILED"}
          [] s = "FAILED" -> {"SUPERSEDED"}
          [] OTHER -> {}
Inactive == {"SUPERSEDED", "CANCELLED"}
NONE == [st |-> "NONE"]
Bound(k) == rows[k] # NONE
Init == rows = [k \in Keys |-> NONE] /\ mark = [k \in Keys |-> FALSE]

Bind(k, c, r, o) ==
    /\ ~Bound(k)
    /\ ~\E k2 \in Keys : Bound(k2) /\ rows[k2].req = r /\ rows[k2].card # c /\ rows[k2].st \notin Inactive
    /\ ~\E k2 \in Keys : Bound(k2) /\ rows[k2].card = c /\ rows[k2].st \notin Inactive
    /\ rows' = [rows EXCEPT ![k] = [st |-> "BOUND", card |-> c, req |-> r, own |-> o]]
    /\ UNCHANGED mark
SetStatus(k, s, fence, swept) ==
    /\ Bound(k) /\ s \in T(rows[k].st)
    /\ (fence => s = "FAILED")
    /\ (s = "SUPERSEDED" /\ mark[k] => swept)
    /\ rows' = [rows EXCEPT ![k].st = s]
    /\ mark' = [mark EXCEPT ![k] = IF fence THEN TRUE ELSE IF s = "SUPERSEDED" THEN FALSE ELSE @]
Crash == UNCHANGED vars
Next == \/ \E k \in Keys, c \in Cards, r \in Reqs, o \in Owners : Bind(k, c, r, o)
        \/ \E k \in Keys, s \in Statuses, f \in BOOLEAN, w \in BOOLEAN : SetStatus(k, s, f, w)
        \/ Crash
Spec == Init /\ [][Next]_vars

OneActivePerCard == \A k1, k2 \in Keys : (k1 # k2 /\ Bound(k1) /\ Bound(k2) /\ rows[k1].card = rows[k2].card)
                       => (rows[k1].st \in Inactive \/ rows[k2].st \in Inactive)        \* SM-007
NoActiveReplay == \A k1, k2 \in Keys : (k1 # k2 /\ Bound(k1) /\ Bound(k2) /\ rows[k1].req = rows[k2].req
                       /\ rows[k1].card # rows[k2].card)
                       => (rows[k1].st \in Inactive \/ rows[k2].st \in Inactive)        \* SM2-007
MarkOnlyFailed == \A k \in Keys : mark[k] => (Bound(k) /\ rows[k].st = "FAILED")          \* SM2-005
Inv == OneActivePerCard /\ NoActiveReplay /\ MarkOnlyFailed
Trans == [][\A k \in Keys : Bound(k) => (rows'[k].st \in {rows[k].st} \cup T(rows[k].st)
            /\ rows'[k].card = rows[k].card /\ rows'[k].req = rows[k].req /\ rows'[k].own = rows[k].own)]_rows
Stable == [][\A k \in Keys : Bound(k) => Bound(k)']_rows
=============================================================================
