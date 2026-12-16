# Scheduling rules

Planbar uses Berlin time. **Dashboard** shows published classes across the school. **Schedule** shows a teacher’s own timetable. **History** shows reference data. Neither drafts nor historical examples reserve a slot or count as attendance.

## From request to publication

| Start here | What happens next |
| --- | --- |
| **Assistant** | Describe the language, level, date and time. For a single class, Planbar tries the requested slot first and suggests other times that day if needed. Choose an option, then **Confirm and publish**. |
| **Create** | Enter a course manually, choose **Create draft** and review it before publishing. |
| **Assistant → Excel +** | Choose **Import and check**, resolve flagged rows, then **Generate schedule draft**. Review the batch before choosing **Publish**. |

Only an administrator can publish. The server checks the selection again against current bookings and saves the change in one transaction. If a slot is taken, choose again. A question about the timetable ends the current proposal. **Saved plans** retains saved work after **Clear chat**.

### What the engine checks

- **Qualifications.** Planbar uses the recorded language and highest supported level. German C1 covers German A1 through C1 only. Entries with positive teaching units (UE) in `deputat.xlsx` with an explicit language and level count as experience. A course request cannot raise a teacher’s level.
- **Time and rooms.** Each session must fit teaching hours, leave, existing bookings and known closures. Recurring courses skip statutory holidays in Baden-Württemberg. Check unrecorded closures, room capacity and equipment separately.
- **Workload.** The solver balances completed and proposed work, including upcoming bookings, against each teacher’s annual target. Exceeding a target triggers a warning. It does not disqualify the teacher.

For formal credentials, configure `PLANBAR_REVIEWER_NAME` and `PLANBAR_REVIEWER_TOKEN` privately and restart. The reviewer checks the document. An administrator records the language, level and stable HTTPS reference in the teacher profile with the reviewer token. Keep access tokens out of document links.

### Excel input

Put the headers in the first 25 rows. Include a course title, period or start and end dates, and UE by year. Check weekdays, times, UE per session and annual totals. The bundled `deputat.xlsx` contains historical records with unresolved rows. Review it before importing.

Named teachers and rooms stay fixed. A blank teacher on a numbered teacher sheet inherits that teacher. Use `Auto` to release an assignment or `Online` for a remote class. The solver keeps a course’s teacher and room consistent across sessions.

## Teaching hours, leave and cover

| Teacher action | Effect |
| --- | --- |
| **Profile → Plan hours** | Set the effective date, weekly periods and optional inclusive end date. Review conflicts before saving. **No weekly limits** removes the weekly restriction. Bookings and leave still apply. |
| **Change → Time off & conflicts** | Save full days or a partial interval. This blocks new assignments and flags affected classes. Published classes remain on the timetable. |
| **Request cover** | Select a candidate for the affected class. Removing leave later does not withdraw a submitted ticket. If nobody can cover, request postponement or cancellation. |

Check **Ticket** for updates. Planbar sends no email. The substitute must accept there. An administrator then approves. A conflict at approval leaves the request pending. Until approval, the original teacher keeps the class and its planned UE.

## Planned and actual UE

One teaching unit (UE) is 45 minutes. Approved cover transfers the planned UE to the substitute. Once the class ends, Planbar counts it as completed automatically. This is a schedule-based record. Use **Attendance and annual UE** to correct the teacher, date or units actually taught. A cancellation frees the slot, preserves planned UE and contributes zero actual UE.

**Dashboard → School year → Load year** combines published and settled plans by calendar year. Resolve open requests and confirm each teacher’s target, source and carryover before closing. Settling one plan leaves the year open. Closing locks the year. Reopen later dependent years first and give a reason.

To reuse a published or settled plan, open it, set **Baseline year** and choose **Review next-year calendar**. Check weekdays, holidays and resources in the new review. The original stays intact.

[Try the demo](quick-start.md) · [Local configuration](setup.md)
