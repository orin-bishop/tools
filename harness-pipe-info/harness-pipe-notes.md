Self-managed Harness uses the same expressions as SaaS. The pipeline can write all of this out itself, so the other AI doesn't need to scrape the execution page. I haven't run this against your instance. I can't reach it from here, and the codebase expressions are from memory plus the ones I saw in the docs.

Drop this in as a Shell Script step. It writes a text file and a JSON file the other AI can read:

```yaml
- step:
    type: ShellScript
    name: Capture run context
    identifier: Capture_run_context
    spec:
      shell: Bash
      source:
        type: Inline
        spec:
          script: |
            cat > run-context.txt <<'EOF'
            Pipeline name:   <+pipeline.name>
            Pipeline id:     <+pipeline.identifier>
            Execution ID:    <+pipeline.executionId>
            Run number:      <+pipeline.sequenceId>
            Execution URL:   <+pipeline.executionUrl>
            Triggered by:    <+pipeline.triggeredBy.name> <+pipeline.triggeredBy.email>
            Trigger type:    <+pipeline.triggerType>
            Repo URL:        <+codebase.repoUrl>
            Branch:          <+codebase.branch>
            Source branch:   <+codebase.sourceBranch>
            Target branch:   <+codebase.targetBranch>
            Commit SHA:      <+codebase.commitSha>
            Commit ref:      <+codebase.commitRef>
            Commit message:  <+codebase.commitMessage>
            EOF

            cat > run-context.json <<'EOF'
            {
              "pipeline_name": "<+pipeline.name>",
              "execution_id": "<+pipeline.executionId>",
              "execution_url": "<+pipeline.executionUrl>",
              "branch": "<+codebase.branch>",
              "commit_sha": "<+codebase.commitSha>",
              "commit_message": "<+codebase.commitMessage>"
            }
            EOF
            cat run-context.txt
```

The commit message can contain quotes or newlines that break the JSON. If that matters, leave it out of the JSON or read it from git inside the step instead.

**Things to check on your instance**

- **Browser URL:** `<+pipeline.executionUrl>` is built from your instance's configured base URL. In a self-managed install, confirm the link opens at your own hostname rather than an internal or default one.
- **Codebase expressions:** the `<+codebase.*>` values only resolve in a CI stage with a codebase configured, and only after the clone step. In a CD-only stage, or one with no codebase, they come back null.
- **Branch versus tag or PR builds:** for tag or PR builds `<+codebase.branch>` can be empty. Use `<+codebase.sourceBranch>` and `<+codebase.targetBranch>` for PRs.
- **Remote pipelines:** if the pipeline YAML itself lives in Git, `<+pipeline.branch>` and `<+pipeline.repo>` give the pipeline's own repo and branch, which can differ from the codebase.
- **Where the expressions work:** to see everything available for a given spot, type `<+` in any field and use the autocomplete. The Harness expressions reference doc in your self-managed docs lists them too.

**Getting the execution details page text itself**

The rendered page isn't something a step can fetch. If the other AI really needs the full run detail (stages, statuses, timings), call the pipeline execution API against your own base URL, for example `/pipeline/api/pipelines/execution/v2/<+pipeline.executionId>` with an `x-api-key` header from a Harness secret. I'd check the exact path in your version's API docs first.

For handing off, attach `run-context.txt` as a pipeline artifact or pass its contents in the AI call's input. If you share how the other AI gets invoked (HTTP step, script, or a connector), I can wire that part up.