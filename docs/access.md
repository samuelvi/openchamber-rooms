# Room access

Every participant installs the same `rooms-web.zip` in **Settings → Extensions** and selects **Allow and enable**.
The [server configuration](administration.md#account-and-group-names) names one owner. Web runs under an
individual Linux account for each person. The server checks the account behind each connection.

## Joining a private room

1. Open **Rooms**. Check the username and role. An eligible account starts with an empty list.
2. Ask the owner for a direct invitation or a request link. A direct invitation makes the room available
   on refresh. Request links require the owner's approval.
3. If requests are enabled, select **Request access**, paste the code or the complete `rooms:request#…`
   value and optionally add a short reason. The value is for pasting into Rooms. Keep it private.
4. Choose **Request access** in the dialog. A pending request gives no access to the project or chat.
   The same dialog shows personal requests and allows cancellation while pending. Repeating a pending request
   returns the same record. **Activity** shows individual notifications.
5. After approval, close the dialog and select **Refresh**. Open the room and choose the project. Its chat,
   agent and Markdown specs are available together. If the administrator enabled the native Web integration,
   reload Web to update **Projects** and browse authorized text files in **Files**.

**Members → Leave room** ends participation in that room. Another active room can still grant the same project.
Only the owner can administer rooms, review applicants or approve agent permissions.

## Granting access as the owner

Review the project list, full conversation history, data and tools before granting access. A grant covers
every project in that room, including later additions. A room with a different set of members can use a
different session in the same project. Both sessions share the project's files and worker privileges.

- **Members → Invite**: select an eligible username or enter up to 50 comma-separated names. Check the
  projects and chat titles before selecting **Invite**. The server validates the whole group before granting access.
- **Members → Generate link**: copy the selected value and send it privately. A new link replaces the previous
  one. **Revoke link** stops new requests through the link. Review previously submitted requests separately.
- **Access requests**: check the applicant, reason, room, projects and chats. Select **Approve** or **Reject**.
  When the room has changed, check the current scope before confirming. A concurrent change blocks approval.
  Close the dialog, refresh and reopen it to review the latest revision.
- **Users**: search accounts and select **View access** for rooms and effective projects. **Suspend** requires
  confirmation and removes memberships, pending requests and reservations across rooms. **Reactivate** allows
  new grants once the account is eligible again. It never restores old grants.
- **Members → Remove** withdraws one invitation. **Activity** includes the latest administrative events.
  Approval history survives revocation. Closed or deleted rooms invalidate open requests and codes.

The request list returns at most 100 records, pending first. Activity shows up to 100 notifications, unread first,
and up to 100 audit events for the owner. Timestamps use the browser's local time for display.

## Connection problems

Check the version and the selected service socket in **Settings → Extensions**. The 0.5 panel expects a 0.5 server.
If the identity is incorrect, stop and check Web's Linux account and socket with the administrator.
An ineligible or suspended account receives an access error. An eligible account with no rooms can ask for an
invitation. If **Request access** is missing, the administrator may have disabled requests.
For an expired or revoked code, ask the owner for a fresh link. After ten attempts in a minute, wait a minute.
The panel refreshes while visible with no dialog open. **Refresh** retries a failed connection.
