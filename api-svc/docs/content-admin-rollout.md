# Dev content editor rollout

`influencer-dev` serves real users. The content editor is a separate ECS service at
`content-admin.internal.example.com/content`. Its task uses a dedicated PostgreSQL role;
the dashboard keeps its read-only role. No existing service needs to stop.

Apply in this order:

1. Publish the backoffice image containing `app.content_main` and `app.content_check`.
2. Provision the `content_editor` DB role and mirror its connection keys to the
   `content-admin` SSM profile. Run `grant-content-editor --env dev --dry-run`,
   then apply the grants in `services/content-editor-grants.sql`.
3. The deployment workflow supplies the existing dev dashboard password and JWT
   secret to the isolated content editor profile, as requested by the operator.
   The content editor still requires password re-entry for every write.
4. Apply the infrastructure plan for the new service with desired count zero
   and DNS disabled. Confirm that the plan does not replace the API, chat,
   dashboard, database, bucket, or their security groups.
5. Deploy the backoffice manifest. The `content` preflight verifies its DB role,
   table privileges, S3 configuration, and login settings before the service
   starts at desired count one. Check the ECS task and `/health` through the ALB.
6. Enable `content_admin_dns_enabled` after the service is healthy. Log in at
   `/content`; list a character's existing content, then perform a reversible
   text edit before creating or deleting any item.

Every create, text edit and delete shows a confirmation followed by a fresh
password prompt. The isolated API verifies `X-Content-Admin-Password` on each
write request as well as the admin session token. The page clears the entered
password immediately and never stores it in browser storage.

Deleting a Shorts/post entry removes its DB record and associated post links.
The editor keeps underlying S3 objects and media rows because other content can
reference them. Cleanup of unreferenced media is a separate operation.
