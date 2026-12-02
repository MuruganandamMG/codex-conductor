"""Run the interactive Codex Conductor wireframe with Textual and sample data."""

import argparse
import asyncio
import json
from pathlib import Path, PureWindowsPath

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, RichLog, Static

from codex_flow.live import safe_text
from codex_flow.tui import HistoryInput


PRIMARY_PROJECT = r"D:\Projects\checkout-service"
SECONDARY_PROJECT = r"D:\Projects\order-service"
RUN = "3f7c4a90-1472-4fc1-a5a0-609de16d5238"
SAVED_RUN = "64ebbf46-4776-412c-9c59-0ce52ee70665"
PLAN_HASH = "8fbbf2948e4a39743888c3e825761258d4dd0edf34b858f679b45f39d3b33b160"
CANDIDATE = "d174e2a18b77181a32e1d7ffe408f85cacb95dbb7a1ec2b95e86cf53829d85bf"
REQUEST = "Add regression tests for expired login sessions."
MANUAL_REQUEST = REQUEST + " Require my sign-off on the expired-session result."
QUESTION = "How is login tested?"
CHECK = "python -m unittest tests.test_login"
STAGES = ("Plan", "Workers", "Checks", "Repair", "Review", "Integration")

# Each row shows the six stages in pipeline order.
STATES = {
    "idle": ("—",) * 6,
    "planning": ("Running", "Queued", "Queued", "Queued", "Queued", "Queued"),
    "approval": ("Ready", "Queued", "Queued", "Queued", "Queued", "Queued"),
    "workers": ("Done", "Running", "Queued", "Queued", "Queued", "Queued"),
    "checks": ("Done", "Done", "Running", "Queued", "Queued", "Queued"),
    "repair": ("Done", "Done", "Failed", "Running", "Queued", "Queued"),
    "review": ("Done", "Done", "Passed", "Done", "Running", "Queued"),
    "attention": ("Done", "Done", "Waiting", "Skipped", "Queued", "Queued"),
    "integration": ("Done", "Done", "Passed", "Done", "Passed", "Running"),
    "completed": ("Done", "Done", "Passed", "Done", "Passed", "Done"),
}
NEXT = {
    "planning": ("approval", "Plan validated. Waiting for human approval."),
    "workers": ("checks", "Worker finished in its managed Git worktree."),
    "checks": ("repair", "Login check failed. Starting repair attempt 1 of 2."),
    "repair": ("review", "Login check passed after repair. Independent review started."),
    "review": ("integration", "Task review passed. Managed integration and final verification started."),
    "integration": ("completed", "Candidate patch and JSON report are ready to inspect."),
}
BANNERS = {
    "idle": ("Ready", "Ask about this project or describe a change.", None, None),
    "planning": ("Planning", "Inspecting the repository and preparing a scoped plan.", "Cancel", "cancel"),
    "approval": ("Approval required", "Review the proposed tasks, allowed writes and checks.", "Review plan", "plan"),
    "workers": ("Workers running", "Following the approved plan in a managed worktree.", "Pause run", "pause"),
    "checks": ("Running checks", "Checking the current candidate against the approved plan.", "Pause run", "pause"),
    "repair": ("Repair in progress", "The login check failed. Repair attempt 1 of 2 is running.", "Pause run", "pause"),
    "review": ("Independent review", "Reviewing the candidate against requirements and check evidence.", "Pause run", "pause"),
    "attention": ("Manual acceptance required", "Record evidence for the expired-session case.", "Review decision", "decision"),
    "integration": ("Integrating", "Preparing the candidate in the managed integration worktree.", "Pause run", "pause"),
    "completed": ("Candidate ready", "Inspect the patch and check evidence before applying changes.", "View patch", "patch"),
    "paused": ("Paused", "The controller confirmed that the run is paused.", "Resume run", "resume"),
    "cancelled": ("Cancelled", "The controller confirmed that owned processes stopped.", None, None),
    "pausing": ("Pause requested", "Waiting for the controller to confirm a safe boundary.", None, None),
    "cancelling": ("Cancel requested", "Waiting for the controller to confirm process shutdown.", None, None),
}
STAGE_DETAILS = (
    ("Codex · read-only planning", "Inspect login tests and define the allowed write scope."),
    ("Codex · task login-tests", "File    tests/test_login.py\nScope   tests/test_login.py\nWorktree   managed / login-tests"),
    ("Flow · login-unit", f"Command   {CHECK}\nEvidence   bound to the tested candidate."),
    ("Codex · bounded repair", "Attempt   1 of 2\nScope     tests/test_login.py\nRe-run    login-unit"),
    ("Codex · independent review", "Criterion   expired-session returns 401 with no session cookie.\nManual acceptance is recorded against the candidate fingerprint."),
    ("Flow · managed integration", "The patch and report become available when integration completes."),
)
PATCH = """diff --git a/tests/test_login.py b/tests/test_login.py
--- a/tests/test_login.py
+++ b/tests/test_login.py
@@ -18,2 +18,7 @@ class LoginTests(TestCase):
         self.assertEqual(response.status_code, 200)

+    def test_expired_session_returns_401(self):
+        response = self.client.get('/account', cookies=self.expired_cookie)
+        self.assertEqual(response.status_code, 401)
+        self.assertNotIn('session', response.cookies)
+"""


class Wireframe(App):
    TITLE = "Codex Conductor wireframe"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: #101719; color: #dce9e5; scrollbar-size-vertical: 1; scrollbar-color: #54776d; scrollbar-background: #101719; }
    #header { height: 5; padding: 0 2; border-bottom: solid #355057; }
    #identity { width: 1fr; height: auto; margin-top: 1; }
    #navigation { width: auto; height: 3; margin-top: 1; }
    Button { background: #1b2b30; color: #deebe7; border: none; min-width: 9; width: auto; height: 3; }
    Button:hover { background: #2a4248; }
    Button:focus { background: #355057; text-style: underline; }
    Button.primary { background: #91ddbc; color: #10191c; text-style: bold; }
    Button.primary:focus { background: #b4f2d6; text-style: bold underline; }
    #navigation Button, #document-actions Button { margin-left: 1; }
    #body { height: 1fr; padding: 1 2 0 2; }
    #overview { height: 100%; min-height: 23; }
    #banner { height: auto; min-height: 5; padding: 0 1; background: #19272b; border: solid #355057; }
    #banner-copy { width: 1fr; height: auto; margin: 0 1 0 0; }
    #banner.attention { border: solid #f0c879; }
    #main { height: 1fr; min-height: 9; margin-top: 1; }
    #stages { width: 31; height: 100%; margin-right: 1; border: solid #355057; padding: 0 1; }
    #stage-heading { height: 1; color: #a4b9b9; }
    #stages Button { width: 100%; height: 1; background: #101719; text-align: left; content-align: left middle; padding: 0 1; }
    #stages Button.selected { color: #b4f2d6; background: #26413a; text-style: bold; }
    #stages Button:focus { text-style: underline; }
    #inspector { width: 1fr; height: 100%; border: solid #355057; padding: 0 1; }
    #activity { height: 7; border: solid #355057; margin-top: 1; padding: 0 1; }
    #activity-title { height: 1; color: #a4b9b9; }
    #feed { height: 1fr; }
    #inspector, #feed { background: #101719; scrollbar-size-vertical: 1; scrollbar-color: #54776d; scrollbar-background: #101719; }
    #document { height: 100%; min-height: 12; border: solid #355057; padding: 0 1; }
    #document-scroll { height: 1fr; }
    #document-copy { height: auto; }
    #evidence { height: 3; }
    #decision-error { height: auto; color: #f0c879; }
    #document-actions { height: 3; margin-top: 1; }
    #shortcuts { height: 1; margin: 0 2; color: #a4b9b9; }
    #composer { height: 3; margin: 0 2; border: solid #54776d; background: #101719; }
    #composer:focus { border: solid #91ddbc; }
    .compact #header, .compact #body { padding-left: 1; padding-right: 1; }
    .compact #composer, .compact #shortcuts { margin-left: 1; margin-right: 1; }
    .compact #overview { min-height: 21; }
    .compact #stages { width: 28; }
    .compact #activity { height: 5; }
    """
    BINDINGS = [Binding(key, action, show=False, priority=True) for key, action in (
        ("f2", "raw"), ("f3", "inspect"), ("f4", "composer"), ("f6", "cycle(1)"),
        ("shift+f6", "cycle(-1)"), ("f8", "step"), ("ctrl+p", "pause"),
        ("ctrl+x", "cancel"), ("escape", "overview"), ("ctrl+q", "quit"),
    )]

    def __init__(self, scenario: str):
        super().__init__()
        self.project = PRIMARY_PROJECT
        self.phase = scenario
        self.run_id = RUN
        self.request = MANUAL_REQUEST if scenario == "attention" else REQUEST
        self.selected = dict(planning=0, workers=1, checks=2, repair=3, review=4, integration=5,
                             attention=2, completed=5).get(scenario, 0)
        self.raw = False
        self.view = "overview"
        self.pending = None
        self.cancelled_from = None
        self.paused = False
        self.accepted = False
        self.primary_action = None
        self.approval_context = None
        self.decision_context = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="header"):
            yield Static(id="identity", markup=False)
            with Horizontal(id="navigation"):
                yield Button("Project", id="project")
                yield Button("Open run", id="runs")
                yield Button("Agents", id="agents")
                yield Button("Help", id="help")
        with VerticalScroll(id="body"):
            with Vertical(id="overview"):
                with Horizontal(id="banner"):
                    yield Static(id="banner-copy", markup=False)
                    yield Button("Continue", id="primary", classes="primary")
                with Horizontal(id="main"):
                    with Vertical(id="stages"):
                        yield Static("STAGES", id="stage-heading", markup=False)
                        for index, stage in enumerate(STAGES):
                            yield Button(stage, id=f"stage-{index}", compact=True)
                    yield RichLog(id="inspector", wrap=True, markup=False, highlight=False)
                with Vertical(id="activity"):
                    yield Static("ACTIVITY", id="activity-title", markup=False)
                    yield RichLog(id="feed", wrap=True, markup=False, highlight=False, max_lines=100)
            with Vertical(id="document"):
                with VerticalScroll(id="document-scroll"):
                    yield Static(id="document-copy", markup=False)
                yield Input(id="evidence", placeholder="Enter observed result or an evidence reference…")
                yield Static(id="decision-error", markup=False)
                with Horizontal(id="document-actions"):
                    yield Button("Back", id="back")
                    yield Button("Continue", id="document-primary", classes="primary")
        yield Static(id="shortcuts", markup=False)
        yield HistoryInput(id="composer", placeholder="Ask about the project or describe a change…")

    def on_mount(self):
        self.adjust_layout(self.size.width)
        self.action_overview()
        seed = {
            "idle": (("Example", QUESTION), ("Example", REQUEST)),
            "approval": (("You", self.request), ("Planning", "Validated one task and one check. Waiting for approval.")),
            "workers": (("Approval", "Human approval recorded for the exact plan hash."),
                        ("Worker", "login-tests started in its managed worktree.")),
            "attention": (("Checks", "Automated login check passed."),
                          ("Controller", "Manual acceptance required for expired-session.")),
            "completed": (("Review", "Final verification and independent review passed."),
                          ("Integration", "Candidate patch and JSON report available.")),
        }
        for author, message in seed.get(self.phase, ()):
            self.write_activity(author, message)

    def on_resize(self, event):
        self.adjust_layout(event.size.width)

    def adjust_layout(self, width):
        self.screen.set_class(width < 100, "compact")
        self.query_one("#shortcuts", Static).update(
            "F6 Stage  F2 Raw  F3 Expand  F4 Input  F8 Demo step  /help" if width < 100 else
            "F6 Stage  F2 Raw  F3 Expand  F4 Input  Ctrl+P Pause  Ctrl+X Cancel  F8 Demo step  /help"
        )
        self.update_identity(width)

    def update_identity(self, width):
        project = PureWindowsPath(self.project).name if width < 100 else self.project
        subtitle = "WIREFRAME" if width < 100 else "WIREFRAME · SAMPLE DATA"
        run = "No run attached" if self.phase == "idle" else self.run_id[:8]
        self.query_one("#identity", Static).update(Text.assemble(
            ("CODEX CONDUCTOR  ", "bold #91ddbc"), (subtitle + "\n", "#a4b9b9"),
            project, ("   /   " + run, "#a4b9b9"),
        ))

    def write_activity(self, author, message):
        entry = Text.assemble((f"{author:<12}", "#91ddbc"), safe_text(message))
        self.query_one("#feed", RichLog).write(entry)

    def state(self):
        return self.pending or ("paused" if self.paused else self.phase)

    def stage_status(self, index):
        phase = self.cancelled_from or self.phase
        status = STATES[phase][index]
        if self.request == MANUAL_REQUEST and index == 3:
            return "Skipped"
        if status == "Running":
            return {"paused": "Paused", "pausing": "Pausing", "cancelling": "Stopping",
                    "cancelled": "Stopped"}.get(self.state(), status)
        return status

    def show_overview(self):
        state = self.state()
        title, description, label, self.primary_action = BANNERS[state]
        if state == "attention" and self.accepted:
            title, description, label, self.primary_action = (
                "Evidence recorded", "Resume to revalidate the candidate with the recorded evidence.", "Resume run", "resume",
            )
        self.update_identity(self.size.width)
        color = "#f0c879" if state in ("approval", "attention", "pausing", "cancelling") else "#91ddbc"
        self.query_one("#banner", Horizontal).set_class(color == "#f0c879", "attention")
        self.query_one("#banner-copy", Static).update(Text.assemble((title + "\n", f"bold {color}"), description))
        primary = self.query_one("#primary", Button)
        primary.display = bool(label)
        if label:
            primary.label = label
        for index, stage in enumerate(STAGES):
            button = self.query_one(f"#stage-{index}", Button)
            button.set_class(index == self.selected, "selected")
            button.label = Text(f"{'›' if index == self.selected else ' '} {stage:<11} {self.stage_status(index)}")
        inspector = self.query_one("#inspector", RichLog)
        inspector.clear()
        inspector.write(self.inspection())

    def inspection(self):
        stage = STAGES[self.selected]
        heading = Text.assemble((f"{stage.upper()}  /  {'RAW OUTPUT' if self.raw else 'STATUS'}\n", "bold #91ddbc"))
        status = self.stage_status(self.selected)
        if status in ("—", "Queued"):
            reason = "Send a change request to start planning." if self.phase == "idle" else "Waiting for the preceding stage."
            return heading + Text(f"\n{reason}")
        if status == "Skipped":
            return heading + Text("\nNo repair was needed in this scenario.")
        owner, detail = STAGE_DETAILS[self.selected]
        if self.raw:
            return heading + Text(f"\n[sample event] stage={stage.lower()} state={status.lower()}\n[sample event] {owner}")
        content = f"\n{owner}\n\n{detail}"
        if self.selected == 0:
            content += f"\n\nRequest\n{self.request}"
        if self.selected == 2:
            content += f"\nResult     {status}"
        if self.selected == 5 and self.phase == "completed":
            content += "\n\ncandidate.patch   /diff\nreport.json       /report"
        return heading + Text(content)

    def document(self, view, title, body, label=None, action=None):
        self.view = view
        self.document_action = action
        self.query_one("#overview").display = False
        panel = self.query_one("#document")
        panel.display = True
        self.query_one("#document-copy", Static).update(Text.assemble((title + "\n\n", "bold #91ddbc"), body))
        self.query_one("#document-scroll").scroll_home(animate=False)
        evidence = self.query_one("#evidence", Input)
        evidence.display = view == "decision"
        evidence.value = ""
        self.query_one("#decision-error", Static).update("")
        primary = self.query_one("#document-primary", Button)
        primary.display = bool(label)
        if label:
            primary.label = label
        self.query_one("#back", Button).focus()

    def open_plan(self):
        if self.phase in ("idle", "planning", "cancelled"):
            self.write_activity("Flow", "No validated plan is available in this scenario.")
            return
        can_approve = self.state() == "approval"
        self.approval_context = (self.run_id, PLAN_HASH) if can_approve else None
        lines = f"Run          {self.run_id}\nPlan hash    {PLAN_HASH}\n\n"
        lines += f"Request          {self.request}\n"
        lines += "Task             login-tests · Add expired-session coverage\n"
        lines += "Allowed writes   tests/test_login.py\nDependencies     None\nRisk             Low\n"
        lines += f"Check            login-unit · {CHECK}\n"
        lines += "Acceptance       An expired session returns 401 without a session cookie.\n"
        if self.request == MANUAL_REQUEST:
            lines += "                 Requires explicit human acceptance of the observed result.\n"
        if can_approve:
            lines += "\nApproval starts writable workers. A revised plan requires new approval."
        self.document("plan", "REVIEW PLAN", Text(lines), "Approve exact plan" if can_approve else None, "approve")

    def open_artifact(self, name):
        if self.phase != "completed":
            self.write_activity("Flow", "Candidate artifacts are available after integration in this example.")
            return
        is_patch = name == "patch"
        file = "candidate.patch" if is_patch else "report.json"
        body = Text(f"Run          {self.run_id}\nCandidate    {CANDIDATE}\nArtifact     {file}\n\n")
        if is_patch:
            for line in PATCH.splitlines(keepends=True):
                style = "#91ddbc" if line.startswith("+") else "#f0a5a5" if line.startswith("-") else ""
                body.append(line, style=style)
        else:
            report = {"run_id": self.run_id, "candidate_fingerprint": CANDIDATE,
                      "checks": [{"id": "login-unit", "state": "passed"}]}
            if self.accepted:
                report["manual_acceptance"] = [{"criterion": "expired-session", "recorded": True}]
            body.append(json.dumps(report, indent=2))
        self.document(name, "CANDIDATE PATCH" if is_patch else "RUN REPORT", body,
                      "View report" if is_patch else "View patch", "report" if is_patch else "patch")

    def action_overview(self):
        self.view = "overview"
        self.approval_context = None
        self.decision_context = None
        self.query_one("#document").display = False
        self.query_one("#overview").display = True
        self.query_one("#body").scroll_home(animate=False)
        self.show_overview()
        self.action_composer()

    def action_composer(self):
        self.query_one(HistoryInput).focus()

    def action_cycle(self, offset):
        if self.view in ("overview", "inspect"):
            self.selected = (self.selected + offset) % len(STAGES)
            self.refresh_inspection()

    def action_raw(self):
        if self.view in ("overview", "inspect"):
            self.raw = not self.raw
            self.refresh_inspection()

    def action_inspect(self):
        if self.view in ("overview", "inspect"):
            self.document("inspect", "STAGE INSPECTOR · READ ONLY", self.inspection())

    def refresh_inspection(self):
        if self.view == "inspect":
            self.action_inspect()
        else:
            self.show_overview()

    def action_pause(self):
        self.request_control("pausing")

    def action_cancel(self):
        self.request_control("cancelling")

    def request_control(self, pending):
        if self.pending or self.phase in ("idle", "completed", "cancelled"):
            return
        if pending == "pausing" and (self.paused or self.phase not in NEXT or self.phase == "planning"):
            return
        self.pending = pending
        self.write_activity("Control", f"{'Pause' if pending == 'pausing' else 'Cancel'} requested for the whole run.")
        self.action_overview()

    def action_step(self):
        if self.pending:
            self.paused = self.pending == "pausing"
            if not self.paused:
                self.cancelled_from = self.phase
                self.phase = "cancelled"
            self.pending = None
            self.write_activity("Controller", f"State confirmed: {self.state()}.")
        elif not self.paused and self.phase in NEXT:
            self.phase, message = NEXT[self.phase]
            self.selected = {"approval": 0, "checks": 2, "repair": 3, "review": 4, "integration": 5, "completed": 5}[self.phase]
            self.write_activity("Controller", message)
        else:
            return
        self.action_overview()

    def reset_session(self, phase, run_id=RUN):
        self.phase, self.run_id = phase, run_id
        self.request = REQUEST
        self.accepted = self.paused = self.raw = False
        self.pending = self.cancelled_from = None
        self.approval_context = None
        self.decision_context = None
        self.selected = 5 if phase == "completed" else 0
        self.query_one("#feed", RichLog).clear()
        self.action_overview()

    def choose(self, action):
        if action == "plan":
            self.open_plan()
        elif action == "approve":
            if self.state() == "approval" and self.approval_context == (self.run_id, PLAN_HASH):
                self.phase, self.selected = "workers", 1
                self.approval_context = None
                self.write_activity("Approval", "Exact plan approved. Sample worker started.")
                self.action_overview()
        elif action in ("patch", "report"):
            self.open_artifact(action)
        elif action == "pause":
            self.action_pause()
        elif action == "cancel":
            self.action_cancel()
        elif action == "resume":
            if self.paused:
                self.paused = False
                self.write_activity("Controller", "Approved run resumed.")
            elif self.phase == "attention" and self.accepted:
                self.phase, self.selected = "review", 4
                self.write_activity("Controller", "Candidate revalidated. Independent task review started.")
            self.action_overview()
        elif action == "decision" and self.state() == "attention" and not self.accepted:
            self.document("decision", "RECORD MANUAL ACCEPTANCE", Text(
                f"Run          {self.run_id}\nCandidate    {CANDIDATE}\n\n"
                "CRITERION · expired-session\nAn expired session returns 401 without a session cookie.\n\n"
                "Enter the observed result or an evidence reference for this candidate."
            ), "Record acceptance", "record-decision")
            self.decision_context = (self.run_id, "expired-session", CANDIDATE)
        elif action == "record-decision" and self.state() == "attention":
            evidence = self.query_one("#evidence", Input).value.strip()
            if not evidence:
                self.query_one("#decision-error", Static).update("Enter evidence before recording acceptance.")
                self.query_one("#evidence", Input).focus()
            elif self.decision_context == (self.run_id, "expired-session", CANDIDATE):
                self.accepted = True
                self.write_activity("Decision", "Acceptance recorded for expired-session. Resume to revalidate.")
                self.action_overview()
        elif action in ("project", "runs"):
            if self.state() not in ("idle", "completed", "cancelled"):
                self.write_activity("Flow", "Resolve the current sample run before switching context.")
                self.action_overview()
            elif action == "runs":
                if self.project == PRIMARY_PROJECT:
                    self.document("runs", "OPEN A SAVED RUN", Text(f"Completed · Login regression coverage\n{SAVED_RUN}"),
                                  "Open completed run", "attach")
                else:
                    self.document("runs", "OPEN A SAVED RUN", Text("No saved runs in this project."))
            else:
                target = SECONDARY_PROJECT if self.project == PRIMARY_PROJECT else PRIMARY_PROJECT
                self.document("project", "CHOOSE A PROJECT", Text(f"Current project\n{self.project}\n\nExample folder\n{target}"),
                              "Use example folder", "switch-project")
        elif action == "switch-project":
            self.project = SECONDARY_PROJECT if self.project == PRIMARY_PROJECT else PRIMARY_PROJECT
            self.reset_session("idle")
        elif action == "attach":
            self.reset_session("completed", SAVED_RUN)
            self.write_activity("Flow", "Attached to the saved sample run.")
        elif action == "agents":
            detail = "\nActive sample worker\nCodex · login-tests\nParent   Flow controller\n" if self.phase == "workers" else ""
            self.document("agents", "AGENTS AND PROVIDERS", Text(
                "Flow controller   Orchestrates this run\nCodex             Enabled in Conductor\n"
                "Antigravity       Planned provider\n" + detail
            ))
        elif action == "help":
            self.document("help", "WIREFRAME CONTROLS", Text(
                f"Ask           {QUESTION}\nChange        {REQUEST}\n\n"
                "F8 advances one sample event. Review and approve the exact plan when prompted.\n"
                "F6 / Shift+F6 select a stage. F2 toggles raw output. F3 opens the inspector.\n"
                "F4 focuses input. Up / Down recall input. Esc returns to overview. Ctrl+Q exits.\n\n"
                "/plan  /diff  /report  /pause  /cancel  /resume  /agents  /help\n"
                "Ctrl+P requests a pause. Ctrl+X requests cancellation. F8 confirms either in the demo."
            ))

    def on_button_pressed(self, event):
        identity = event.button.id
        if identity.startswith("stage-"):
            self.selected = int(identity.split("-")[1])
            self.show_overview()
        elif identity == "back":
            self.action_overview()
        elif identity == "primary":
            self.choose(self.primary_action)
        elif identity == "document-primary":
            self.choose(self.document_action)
        else:
            self.choose(identity)

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id == "evidence":
            self.choose("record-decision")
            return
        line = event.value.strip()
        if not line:
            return
        event.input.remember(line)
        event.input.value = ""
        commands = {"/plan": "plan", "/diff": "patch", "/report": "report", "/pause": "pause",
                    "/cancel": "cancel", "/resume": "resume", "/agents": "agents", "/help": "help"}
        if line in commands:
            self.choose(commands[line])
        elif line.startswith("/"):
            self.write_activity("Flow", "This command is outside the wireframe. Open /help for the sample controls.")
            self.action_overview()
        elif line.casefold().rstrip("?") == QUESTION.casefold().rstrip("?"):
            self.write_activity("You", line)
            self.write_activity("Read-only", "Login unit cases are in tests/test_login.py. The sample run covers expired sessions.")
            self.action_overview()
        elif line.casefold().rstrip(".") == REQUEST.casefold().rstrip(".") and self.state() in ("idle", "completed", "cancelled"):
            self.reset_session("planning")
            self.write_activity("You", line)
            self.write_activity("Planning", "Read-only planning started. F8 advances the sample event.")
        else:
            self.write_activity("Flow", "Open /help for a sample question and change request.")
            self.action_overview()


async def capture(app, path, size, view):
    async with app.run_test(size=size) as pilot:
        if view == "plan":
            app.open_plan()
        elif view in ("patch", "report"):
            app.open_artifact(view)
        await pilot.pause()
        app.save_screenshot(path.name, path=str(path.parent))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=tuple(STATES), default="idle")
    parser.add_argument("--capture", type=Path, help="Save a headless Textual SVG capture.")
    parser.add_argument("--view", choices=("overview", "plan", "patch", "report"), default="overview")
    parser.add_argument("--size", type=int, nargs=2, default=(116, 33), metavar=("COLS", "ROWS"))
    args = parser.parse_args()
    app = Wireframe(args.scenario)
    if args.capture:
        asyncio.run(capture(app, args.capture, tuple(args.size), args.view))
    else:
        app.run()


if __name__ == "__main__":
    main()
