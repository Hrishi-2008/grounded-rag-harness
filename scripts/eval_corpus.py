"""Longer policy documents for the retrieval eval (eval/golden.jsonl).

A's small fixtures are mostly one chunk per section, so chunk size would not change anything.
These four documents have sections of 300 to 450 tokens so that 128, 256 and 384 token chunks
really differ. Each is a valid A NormalizedDocument plus a manifest, built with
tests.component_b.helpers.a_record by `scripts/make_fixtures.py`.
"""

import hashlib

from tests.component_b.helpers import H, P, a_record

MANIFEST = {"trust_level": "approved", "owner_department": "HR", "effective_date": "2026-01-01"}

DOCS: dict[str, dict] = {
    "eval_leave_policy": {
        "id": "EV1",
        "title": "Leave and Time Off Policy",
        "path": "/hr/policies/leave.pdf",
        "sections": {
            "Annual and sick leave": [
                "This policy explains how time away from work is earned, approved and recorded. It applies to every permanent employee of the company, in every office, from the first day of employment. Temporary staff and contractors follow the terms of their own agreements instead.",
                "Full-time employees receive 24 days of paid annual leave per calendar year. Leave accrues at two days for every month worked, so an employee who joins in July receives 12 days for the first year. Part-time employees receive leave in proportion to their contracted hours.",
                "Up to 5 unused days may be carried over into the following year. Carried-over days must be taken by 31 March, after which they expire without payment. Managers are expected to encourage staff to take their full allowance and to plan coverage in advance.",
                "Employees are entitled to 12 days of paid sick leave per year. A medical certificate is required when an absence lasts longer than three consecutive working days. Sick leave cannot be carried over and is not paid out when employment ends.",
                "An employee who is unwell must tell their manager before 10:00 on the first day of absence, by phone or message rather than by email. The manager records the absence in the HR portal the same day. Repeated short absences may lead to a supportive conversation with HR.",
            ],
            "Family leave and holidays": [
                "Birth mothers receive 26 weeks of paid maternity leave, which may start up to four weeks before the expected due date. Employees keep all benefits, including the pension contribution, while they are on maternity leave. They may return to the same role or an equivalent one.",
                "Partners receive 4 weeks of paid paternity leave, which must be taken within six months of the birth. Adoptive parents receive the same entitlement as birth parents, counted from the day the child is placed with the family. Leave may be taken in one block or in two shorter blocks.",
                "Employees may take 5 days of paid bereavement leave on the death of a spouse, child or parent, and 2 days for the death of another close relative. Further unpaid time can be agreed with the line manager. HR can arrange counselling support through the employee assistance programme.",
                "The company observes 11 public holidays each year, and the dates are published in the HR portal every December. An employee who is asked to work on a public holiday receives a day off in lieu, to be taken within 30 days. Holiday pay is never combined with the day in lieu.",
                "Leave requests are submitted in the HR portal. Requests for more than five consecutive days must be made at least 14 days in advance. The line manager approves or declines the request within three working days and gives a reason for any refusal.",
            ],
        },
    },
    "eval_travel_policy": {
        "id": "EV2",
        "title": "Travel and Expenses Policy",
        "path": "/finance/policies/travel.pdf",
        "sections": {
            "Booking and allowances": [
                "This policy covers business travel and the costs that employees can claim back. It applies to all employees and to contractors who are explicitly allowed to travel on company business. Travel must have a clear business purpose and be approved before it is booked.",
                "All flights and trains must be booked through the corporate travel portal, called Wayfinder. Economy class is required for flights shorter than six hours, while premium economy is allowed for longer flights. Business class needs the written approval of a director.",
                "Hotel bookings are capped at 180 euros per night in major cities and 120 euros elsewhere. The cap includes breakfast but not local taxes. Employees who choose a more expensive hotel pay the difference themselves.",
                "A daily meal allowance of 45 euros applies on domestic trips, and 65 euros on international trips. The allowance is paid without receipts. Alcohol is never reimbursable, and the allowance is reduced when meals are provided by a host or a conference.",
                "Employees who use a private car for business are reimbursed 0.42 euros per kilometre driven. Parking fees and road tolls are reimbursed in full against receipts. Fuel for a private car is not claimed separately because the mileage rate already includes it.",
            ],
            "Claims and approvals": [
                "Expense reports must be submitted within 30 days of the end of the trip. Original receipts are required for every item above 25 euros, and a photo of the receipt is accepted. Claims that arrive late may be rejected by finance without further notice.",
                "The line manager approves the report first, and finance then pays it in the next payroll run. Employees can follow the status of every claim in the expenses tool. Questions about a rejected item should be sent to the finance helpdesk within ten days.",
                "Corporate cards are issued to employees who travel more than six times a year. The card is to be used for business costs only, and personal purchases on the card must be repaid within 14 days. A lost card must be reported to the card provider and to finance at once.",
                "Any single expense above 2,000 euros needs prior written approval from a director. Client entertainment above 150 euros per head needs approval from finance in advance. Approvals given after the event are only granted in exceptional circumstances.",
                "Gifts to clients and suppliers must not exceed 50 euros in value and must be recorded in the gift register. Employees must not accept gifts above the same value. Any offer that looks like an attempt to influence a business decision is reported to the compliance officer.",
            ],
        },
    },
    "eval_security_policy": {
        "id": "EV3",
        "title": "Information Security Policy",
        "path": "/it/policies/security.pdf",
        "sections": {
            "Accounts and devices": [
                "This policy protects company and customer information. It applies to everyone who uses company systems, including contractors and temporary staff. Breaking the policy can lead to disciplinary action and, for serious cases, to legal action.",
                "Passwords must be at least 14 characters long and are changed every 180 days. The last 12 passwords cannot be reused. Multi-factor authentication is mandatory for all remote access and for every administrator account.",
                "Company laptops use full-disk encryption and lock automatically after 5 minutes of inactivity. Employees must not disable the security software or install programs that the IT department has not approved. Lost or stolen laptops are reported immediately.",
                "Personal phones and tablets may read company email only through the managed mobile application. Company files must not be copied to personal cloud storage or to USB sticks. The IT department can remotely wipe the managed application if a device is lost.",
                "Guests receive a separate wireless network that has no access to internal systems. Visitors must wear a badge and be accompanied in all areas that contain servers or customer records. Tailgating through secured doors is not allowed.",
            ],
            "Data and incidents": [
                "Data is classified as Public, Internal, Confidential or Restricted. Restricted data, such as customer payment details and health records, must never be stored on laptops or sent by email. It may only be handled in the approved secure systems.",
                "Confidential documents are shared only with named people who need them for their work. Sharing links must expire after 30 days. Documents are labelled with their classification in the header and the footer.",
                "Suspected security incidents must be reported to the security desk within one hour, by phone on extension 5555 or by email to security@example.test. Employees must not investigate on their own or delete anything. The security team decides on the next steps and informs management.",
                "Employees receive simulated phishing tests every quarter. A suspicious message is reported with the Report Phish button in the mail program and must not be forwarded to colleagues. Repeated failures in the test lead to extra training.",
                "Vendors with access to Confidential data must sign a data processing agreement and complete the annual security questionnaire. The procurement team keeps the signed agreements. A vendor that suffers a breach must tell the company within 24 hours.",
            ],
        },
    },
    "eval_remote_policy": {
        "id": "EV4",
        "title": "Remote Work Policy",
        "path": "/hr/policies/remote.pdf",
        "sections": {
            "Eligibility and hours": [
                "This policy describes when and how employees may work away from the office. Remote work is a privilege that depends on the needs of the team and of the business. It can be changed or withdrawn with reasonable notice.",
                "Employees may work remotely up to 3 days per week once they have completed their six-month probation period. Roles that need on-site equipment, such as laboratory staff and receptionists, are excluded. The manager and the employee agree the weekly pattern in writing.",
                "Remote employees must be available between 10:00 and 15:00 local time on working days. Team meetings are scheduled inside these core hours. Outside them, employees may arrange their time flexibly, within the working time limits of the law.",
                "Every team keeps a shared calendar showing who is in the office. Employees update it by Friday for the following week. Meetings that need everyone in the room are planned at least a week ahead.",
                "Performance is judged on results and not on the hours spent online. Managers hold a weekly one-to-one conversation with each remote employee. Concerns about workload are raised early rather than at the yearly review.",
            ],
            "Equipment, costs and safety": [
                "The company provides a laptop, a monitor and a headset for remote work. A one-time home office allowance of 300 euros is paid after the first month of remote work, to be used for a desk or a chair. Equipment remains the property of the company.",
                "The company reimburses 30 euros per month toward home internet costs, on submission of a bill. Electricity and heating costs are not reimbursed. Employees confirm each quarter that they still work remotely.",
                "Working from another country for more than 14 days per year requires the approval of HR and a tax review. Employees may not work remotely from countries on the sanctions list. Time spent abroad without approval can lead to tax and insurance problems for the employee.",
                "Employees must keep a safe workspace with a suitable chair and good lighting. Work-related injuries at home are reported within 48 hours using the incident form. HR may ask for a short photo check of the workspace.",
                "Confidential calls and documents must be protected from family members and visitors. Employees do not work in public places where a screen can be seen by others. A privacy screen can be requested from the IT department.",
            ],
        },
    },
}


def _record(name: str, spec: dict) -> dict:
    page: list = [H(1, spec["title"])]
    for heading, paragraphs in spec["sections"].items():
        page.append(H(2, heading))
        page += [P(p) for p in paragraphs]
    record = a_record(
        [page],
        document_id=spec["id"],
        tenant_id="TENANT_ACME",
        ingestion_id=f"ING-EVAL-{spec['id']}",
        trace_id=f"TRACE-EVAL-{spec['id']}",
        content_hash="sha256:" + hashlib.sha256(f"eval {name}".encode()).hexdigest(),
        title=spec["title"],
    )
    return record.model_dump(mode="json")


def build() -> dict[str, tuple[dict, dict]]:
    return {
        name: (_record(name, spec), {**MANIFEST, "source_path": spec["path"]})
        for name, spec in DOCS.items()
    }
