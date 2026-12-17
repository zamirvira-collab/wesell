"""Owner-only onboarding and offboarding case register.

Operational tracking, not payroll, legal eligibility, employment decisions or
automatic access revocation. Each case snapshots a versioned checklist. No
free-text sensitive employee details or third-party communications.
"""
from flask import abort, flash, g, redirect, request, url_for
from wesell_hr import employee, parse_date, private_response, row_id, today

PAGE_SIZE = 40
VERSION = 1
KINDS = {"onboarding": "Onboarding", "offboarding": "Offboarding"}
STATES = {"open": "In progress", "completed": "Completed", "cancelled": "Cancelled"}
OUTCOMES = {"pending": "Pending", "completed": "Completed", "not_applicable": "Not applicable"}
CANCEL_REASONS = {"no_longer_needed": "Case no longer needed", "created_in_error": "Created in error",
                  "superseded": "Superseded by a revised case"}
# key, work area, title, guidance, optional (specific reason for N/A)
TEMPLATES = {
    "onboarding": (
        ("employment_profile", "Administration", "Confirm employment details",
         "Review job title, work location, employment type and start date in the HR profile. Confirm classification and employment terms with qualified HR or legal support.", ""),
        ("agreement", "Administration", "Employment offer and agreement",
         "Provide approved terms and retain copies. If a signature is needed, use the employment document workflow or another appropriate method.", ""),
        ("eligibility", "Compliance", "Employment eligibility verification",
         "Follow the applicable official verification process and its deadlines. Keep Form I-9 and identity evidence in the designated secure system, not this portal.", ""),
        ("payroll", "Finance", "Payroll and timekeeping setup",
         "Confirm pay schedule, wage and overtime classification, time reporting, authorized tax forms and secure payroll setup. Never enter bank or tax identifiers here.", ""),
        ("notices", "Compliance", "Workplace notices and employee rights",
         "Review federal, state and local notice requirements, wage notices, workplace rights notices and postings; provide applicable copies in the appropriate language.", ""),
        ("policies", "Administration", "Policies and employee support",
         "Review handbook, reporting channels, anti-discrimination and anti-retaliation policies, accommodation process, leave and break policies.", ""),
        ("benefits", "Administration", "Benefits and leave orientation",
         "Review eligible benefits, paid sick leave, time-off policies and enrollment or waiver deadlines. Explain where employees can ask questions.", ""),
        ("training", "Compliance", "Required workplace training",
         "Review applicable safety, harassment prevention and role-specific training; record it in the employment records and training log.", ""),
        ("portal_access", "Technology", "Employee portal access",
         "If needed, issue individual sign-in access, confirm authenticator enrollment and review least-privilege permissions. Do not share owner credentials.", "Employee does not require a portal account"),
        ("equipment", "Technology", "Equipment and workplace setup",
         "Confirm equipment and software access, workplace safety, security policies and necessary accommodations.", "No company equipment or workspace setup needed"),
        ("orientation", "Administration", "Manager orientation and follow-up",
         "Confirm reporting contact, role expectations, support channels and a follow-up conversation.", ""),
    ),
    "offboarding": (
        ("separation_review", "Administration", "Review separation and effective date",
         "Confirm the employment decision and effective date through the appropriate independent review. Consider protected leave, accommodations, retaliation risk and applicable procedures. This case is not the decision.", ""),
        ("final_pay", "Finance", "Final wages and accrued entitlements",
         "Verify applicable final-pay deadlines, earned wages, commissions, eligible accrued vacation and reimbursements with payroll. Confirm actual handling independently of equipment return or any release.", ""),
        ("notices", "Compliance", "Separation notices and employee information",
         "Review applicable separation notices, unemployment information, benefits notices and any other required communications. Deliver through the approved process.", ""),
        ("benefits", "Administration", "Benefits and leave follow-up",
         "Review benefit continuation, outstanding leave or claims, and any required employee notices with the plan administrator.", ""),
        ("employee_copies", "Administration", "Employee records and document copies",
         "Provide appropriate copies and a contact for personnel and payroll record requests after departure, including an alternative to portal access.", ""),
        ("access_revoked", "Technology", "WE-SELL employee login disabled",
         "Use Manage login access to revoke the employee account when authorized. The checklist checks that no active WE-SELL login or pending activation remains; this does not remove other system access.", ""),
        ("other_access", "Technology", "Other systems and dealership access",
         "Review Microsoft 365, external applications, shared credentials, device access and dealership assignments; remove access through the appropriate administrator.", ""),
        ("equipment", "Technology", "Equipment and property return",
         "Arrange the return of company equipment or property separately from wage payment.", "No company property was issued"),
        ("handover", "Administration", "Business handover and optional exit discussion",
         "Review transfer of business responsibilities; offer an optional exit discussion where appropriate, without coercion.", "No handover or exit discussion applicable"),
        ("retention", "Compliance", "Records retention and preservation",
         "Confirm secure retention of relevant records, any applicable preservation hold, and completion of open employee-record requests through the authorized process.", ""),
    ),
}


def init_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_hr_lifecycle_cases (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            employee_id BIGINT NOT NULL REFERENCES wesell_employee_roster(id),
            kind TEXT NOT NULL CHECK (kind IN ('onboarding','offboarding')),
            template_version INTEGER NOT NULL CHECK (template_version > 0),
            effective_on DATE NOT NULL,
            status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','completed','cancelled')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            closed_at TIMESTAMPTZ,
            CHECK ((status='open' AND closed_at IS NULL) OR
                   (status<>'open' AND closed_at IS NOT NULL))
        )
    """)
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS wesell_hr_lifecycle_one_open
        ON wesell_hr_lifecycle_cases(employee_id) WHERE status='open'""")
    conn.execute("""CREATE INDEX IF NOT EXISTS wesell_hr_lifecycle_case_index
        ON wesell_hr_lifecycle_cases(employee_id,id DESC)""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_hr_lifecycle_tasks (
            case_id BIGINT NOT NULL REFERENCES wesell_hr_lifecycle_cases(id),
            task_key TEXT NOT NULL,
            position INTEGER NOT NULL,
            work_area TEXT NOT NULL,
            title TEXT NOT NULL,
            guidance TEXT NOT NULL,
            na_reason TEXT NOT NULL DEFAULT '',
            due_on DATE,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','completed','not_applicable')),
            resolved_at TIMESTAMPTZ,
            PRIMARY KEY(case_id,task_key),
            UNIQUE(case_id,position),
            CHECK ((status='pending' AND resolved_at IS NULL) OR
                   (status<>'pending' AND resolved_at IS NOT NULL)),
            CHECK (status<>'not_applicable' OR na_reason<>'')
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_hr_lifecycle_events (
            id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            case_id BIGINT NOT NULL REFERENCES wesell_hr_lifecycle_cases(id),
            task_key TEXT,
            action TEXT NOT NULL CHECK (action IN ('created','effective_date_changed','task_updated','completed','cancelled','reopened')),
            detail TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""CREATE INDEX IF NOT EXISTS wesell_hr_lifecycle_event_index
        ON wesell_hr_lifecycle_events(case_id,id DESC)""")


def event(conn, case_id, action, detail, task_key=None):
    conn.execute("INSERT INTO wesell_hr_lifecycle_events(case_id,task_key,action,detail) VALUES(?,?,?,?)",
                 (case_id,task_key,action,detail))


def active_case(conn, employee_id):
    return conn.execute("SELECT id FROM wesell_hr_lifecycle_cases WHERE employee_id=? AND status='open'",
                        (employee_id,)).fetchone()


def create_case(conn, identifier, form):
    roster = employee(conn, "cars", identifier, lock=True)
    kind = form.get("kind")
    if kind not in TEMPLATES:
        raise ValueError("Select onboarding or offboarding.")
    if kind == "onboarding" and roster["archived_at"]:
        raise ValueError("Restore the roster entry before starting a new onboarding case.")
    effective = parse_date(form.get("effective_on", ""), "Planned effective date", required=True)
    if active_case(conn, identifier):
        raise ValueError("An active case already exists. Complete or cancel it before starting another.")
    row = conn.execute("""INSERT INTO wesell_hr_lifecycle_cases(employee_id,kind,template_version,effective_on)
        VALUES(?,?,?,?) RETURNING id""", (identifier,kind,VERSION,effective)).fetchone()
    case_id=row["id"]
    for position,(key,area,title,guidance,na) in enumerate(TEMPLATES[kind],1):
        conn.execute("""INSERT INTO wesell_hr_lifecycle_tasks(case_id,task_key,position,work_area,title,guidance,na_reason)
            VALUES(?,?,?,?,?,?,?)""",(case_id,key,position,area,title,guidance,na))
    event(conn,case_id,"created",f"{KINDS[kind]} case created; planned date {effective}; checklist version {VERSION}.")
    return case_id


def get_case(conn, identifier, case_id, lock=False):
    roster = employee(conn, "cars", identifier, lock=lock)
    row = conn.execute("SELECT * FROM wesell_hr_lifecycle_cases WHERE employee_id=? AND id=?"+
                       (" FOR UPDATE" if lock else ""), (identifier,row_id(case_id))).fetchone()
    if not row:
        abort(404)
    return roster,row


def tasks_for(conn, case_id):
    return conn.execute("SELECT * FROM wesell_hr_lifecycle_tasks WHERE case_id=? ORDER BY position",(case_id,)).fetchall()


def login_disabled(conn, identifier):
    # All identity-changing owner and employee routes already lock the roster.
    # No account is equivalent to no WE-SELL employee portal access.
    row=conn.execute("""SELECT enabled,password_hash,activation_hash,session_hash
        FROM wesell_staff_accounts WHERE employee_id=?""",(identifier,)).fetchone()
    return not row or (not row["enabled"] and not row["password_hash"] and not row["activation_hash"] and not row["session_hash"])


def update_case(conn, identifier, case_id, form):
    roster,case = get_case(conn,identifier,case_id,lock=True)
    action=form.get("action")
    if action=="reopen":
        if case["status"]!="completed" or active_case(conn,identifier):
            raise ValueError("This completed case cannot be reopened while another case is active.")
        if case["kind"]=="onboarding" and roster["archived_at"]:
            raise ValueError("Restore the roster entry before reopening onboarding.")
        if form.get("confirm")!="yes":
            raise ValueError("Confirm that the case needs correction.")
        conn.execute("UPDATE wesell_hr_lifecycle_cases SET status='open',closed_at=NULL WHERE id=?",(case_id,))
        event(conn,case_id,"reopened","Completed case reopened for correction.")
        return
    if case["status"]!="open":
        raise ValueError("This case is closed.")
    if action=="change_date":
        value=parse_date(form.get("effective_on",""),"Planned effective date",required=True)
        if value.isoformat()!=str(case["effective_on"]):
            conn.execute("UPDATE wesell_hr_lifecycle_cases SET effective_on=? WHERE id=?",(value,case_id))
            event(conn,case_id,"effective_date_changed",f"Planned date changed from {case['effective_on']} to {value}.")
    elif action=="task":
        key=form.get("task_key","")
        row=conn.execute("SELECT * FROM wesell_hr_lifecycle_tasks WHERE case_id=? AND task_key=?",
                         (case_id,key)).fetchone()
        if not row:
            abort(404)
        status=form.get("status")
        if status not in OUTCOMES or (status=="not_applicable" and not row["na_reason"]):
            raise ValueError("Select an available task status.")
        due=parse_date(form.get("due_on",""),"Task due date")
        changed=status!=row["status"]
        if changed and status!="pending" and form.get("confirm")!="yes":
            raise ValueError("Confirm the recorded outcome before marking the task resolved.")
        if status=="completed" and key=="access_revoked" and not login_disabled(conn,identifier):
            raise ValueError("Revoke the WE-SELL employee login before completing this task.")
        if not changed and (due.isoformat() if due else None)==(str(row["due_on"]) if row["due_on"] else None):
            return
        if changed:
            stamp="NULL" if status=="pending" else "CURRENT_TIMESTAMP"
        else:
            stamp="resolved_at"
        conn.execute(f"""UPDATE wesell_hr_lifecycle_tasks SET status=?,due_on=?,resolved_at={stamp}
            WHERE case_id=? AND task_key=?""",(status,due,case_id,key))
        detail=f"{row['title']}: {OUTCOMES[row['status']]} → {OUTCOMES[status]}; deadline {row['due_on'] or 'not set'} → {due or 'not set'}."
        if status=="not_applicable":
            detail+=f" Reviewed reason: {row['na_reason']}."
        event(conn,case_id,"task_updated",detail,key)
    elif action=="complete":
        if form.get("confirm")!="yes":
            raise ValueError("Confirm that the case checklist has been reviewed.")
        tasks=tasks_for(conn,case_id)
        if not tasks or any(t["status"]=="pending" for t in tasks):
            raise ValueError("Resolve all checklist tasks before closing the case.")
        if case["kind"]=="offboarding" and not login_disabled(conn,identifier):
            raise ValueError("WE-SELL employee login is enabled or pending; review access before closing this case.")
        if case["kind"]=="onboarding" and roster["archived_at"]:
            raise ValueError("The roster entry is archived. Review the case before closing onboarding.")
        conn.execute("UPDATE wesell_hr_lifecycle_cases SET status='completed',closed_at=CURRENT_TIMESTAMP WHERE id=?",(case_id,))
        event(conn,case_id,"completed","Administrator marked the operational checklist completed.")
    elif action=="cancel":
        reason=form.get("reason")
        if reason not in CANCEL_REASONS or form.get("confirm")!="yes":
            raise ValueError("Choose the cancellation reason and confirm.")
        conn.execute("UPDATE wesell_hr_lifecycle_cases SET status='cancelled',closed_at=CURRENT_TIMESTAMP WHERE id=?",(case_id,))
        event(conn,case_id,"cancelled",f"Case cancelled: {CANCEL_REASONS[reason]}.")
    else:
        raise ValueError("Select an available case action.")


def case_rows(conn, current_day, page, state="all", kind="", identifier=None):
    clauses=["e.division='cars'"]
    values=[]
    if identifier is not None:
        employee(conn,"cars",identifier)
        clauses.append("c.employee_id=?");values.append(identifier)
    if state!="all":
        clauses.append("c.status=?");values.append(state)
    if kind:
        clauses.append("c.kind=?");values.append(kind)
    sql="""SELECT c.*,e.name,e.role,e.archived_at,
        (SELECT COUNT(*) FROM wesell_hr_lifecycle_tasks t WHERE t.case_id=c.id) AS total,
        (SELECT COUNT(*) FROM wesell_hr_lifecycle_tasks t WHERE t.case_id=c.id AND t.status<>'pending') AS resolved,
        (SELECT COUNT(*) FROM wesell_hr_lifecycle_tasks t WHERE t.case_id=c.id AND t.status='pending' AND t.due_on<?) AS overdue
        FROM wesell_hr_lifecycle_cases c JOIN wesell_employee_roster e ON e.id=c.employee_id
        WHERE """+" AND ".join(clauses)+""" ORDER BY CASE WHEN c.status='open' THEN 0 ELSE 1 END, c.effective_on DESC,c.id DESC
        LIMIT ? OFFSET ?"""
    return conn.execute(sql,(current_day,*values,PAGE_SIZE+1,(page-1)*PAGE_SIZE)).fetchall()


def lifecycle_totals(conn, current_day):
    return conn.execute("""
        SELECT
        (SELECT COUNT(*) FROM wesell_hr_lifecycle_cases c JOIN wesell_employee_roster e ON e.id=c.employee_id
         WHERE e.division='cars' AND c.status='open' AND c.kind='onboarding') AS onboarding,
        (SELECT COUNT(*) FROM wesell_hr_lifecycle_cases c JOIN wesell_employee_roster e ON e.id=c.employee_id
         WHERE e.division='cars' AND c.status='open' AND c.kind='offboarding') AS offboarding,
        (SELECT COUNT(*) FROM wesell_hr_lifecycle_tasks t JOIN wesell_hr_lifecycle_cases c ON c.id=t.case_id
         JOIN wesell_employee_roster e ON e.id=c.employee_id
         WHERE e.division='cars' AND c.status='open' AND t.status='pending' AND t.due_on<?) AS overdue,
        (SELECT COUNT(*) FROM wesell_hr_lifecycle_cases c JOIN wesell_employee_roster e ON e.id=c.employee_id
         WHERE e.division='cars' AND c.status='completed') AS completed
    """,(current_day,)).fetchone()


def register_routes(portal,db,owner_required,csrf,verify_csrf):
    from wesell_admin_employees import ROLES
    def guard():
        if g.get("ws_admin_division")!="cars":
            abort(404)
    def page_number():
        return max(1,min(100000,request.args.get("page",1,type=int)))

    @portal.get("/employees/lifecycle")
    @owner_required
    def employee_lifecycle_queue():
        guard()
        state=request.args.get("state","open")
        kind=request.args.get("kind","")
        if state not in (*STATES,"all") or kind not in (*KINDS,""):
            abort(400)
        page=page_number()
        current=today()
        with db() as conn:
            rows=case_rows(conn,current,page,state,kind)
            totals=lifecycle_totals(conn,current)
        return private_response("wesell/hr_lifecycle_queue.html",rows=rows[:PAGE_SIZE],more=len(rows)>PAGE_SIZE,
            page=page,state=state,kind=kind,totals=totals,kinds=KINDS,states=STATES,roles=ROLES,csrf=csrf())

    @portal.route("/employees/<int:identifier>/lifecycle",methods=["GET","POST"])
    @owner_required
    def employee_lifecycle(identifier):
        guard()
        if request.method=="POST":
            verify_csrf()
            try:
                with db() as conn:
                    case_id=create_case(conn,identifier,request.form)
            except ValueError as exc:
                flash(str(exc))
                return redirect(url_for("owner_portal.employee_lifecycle",identifier=identifier),code=303)
            flash("Case created. Set task deadlines after reviewing applicable requirements.")
            return redirect(url_for("owner_portal.employee_lifecycle_case",identifier=identifier,case_id=case_id),code=303)
        page=page_number()
        current=today()
        with db() as conn:
            roster=employee(conn,"cars",identifier)
            rows=case_rows(conn,current,page,identifier=identifier)
            active=active_case(conn,identifier)
        return private_response("wesell/hr_lifecycle_employee.html",roster=roster,rows=rows[:PAGE_SIZE],more=len(rows)>PAGE_SIZE,
            page=page,active=active,kinds=KINDS,states=STATES,roles=ROLES,today=current.isoformat(),csrf=csrf())

    @portal.route("/employees/<int:identifier>/lifecycle/<int:case_id>",methods=["GET","POST"])
    @owner_required
    def employee_lifecycle_case(identifier,case_id):
        guard()
        if request.method=="POST":
            verify_csrf()
            try:
                with db() as conn:
                    update_case(conn,identifier,case_id,request.form)
            except ValueError as exc:
                flash(str(exc))
            else:
                flash("Case updated.")
            return redirect(url_for("owner_portal.employee_lifecycle_case",identifier=identifier,case_id=case_id),code=303)
        current=today()
        page=page_number()
        with db() as conn:
            roster,case=get_case(conn,identifier,case_id)
            tasks=tasks_for(conn,case_id)
            events=conn.execute("""SELECT * FROM wesell_hr_lifecycle_events WHERE case_id=?
                ORDER BY id DESC LIMIT ? OFFSET ?""",(case_id,PAGE_SIZE+1,(page-1)*PAGE_SIZE)).fetchall()
            active=active_case(conn,identifier)
            disabled=login_disabled(conn,identifier) if case["kind"]=="offboarding" else None
        return private_response("wesell/hr_lifecycle_case.html",roster=roster,case=case,tasks=tasks,
            resolved=sum(t["status"]!="pending" for t in tasks),
            overdue=sum(1 for t in tasks if t["status"]=="pending" and t["due_on"] and str(t["due_on"])<current.isoformat()),
            events=events[:PAGE_SIZE],more=len(events)>PAGE_SIZE,page=page,active=active,login_disabled=disabled,
            kinds=KINDS,states=STATES,outcomes=OUTCOMES,reasons=CANCEL_REASONS,today=current.isoformat(),csrf=csrf())
