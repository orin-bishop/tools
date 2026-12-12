Yeah, so I'm using regular harness and for my pipelines, and I want to be able to, get the pipeline run link, right, directly, and like, be able to save it as a variable somewhere, because in other parts of my pipeline, I have HTML or text files or other places where I want to have this, but I want to be able to save that link somehow. I figured there's some kind of like pipeline level, like variable that's like built into harness. So I just want to be able to easily snag that and give it to another AI to use that in the current pipe I already have. So this should be not too bad. Thank you.

Harness has a built-in expression for this, <+pipeline.executionUrl>, which resolves to the link to the current pipeline run. The docs I found show the same pattern at the step and stage level (<+step.executionUrl>, <+stage.execution_url> in the newer syntax). I didn't see the pipeline-level one on a page I could pull up, so confirm it by typing <+pipeline.exec in a field and checking the autocomplete.

Using it in other parts of the pipeline

Anywhere you can type an expression (a Shell Script step, an HTTP step, a notification, an env var), reference it directly:

yaml
- step:
    type: ShellScript
    name: Save run link
    identifier: Save_run_link
    spec:
      shell: Bash
      source:
        type: Inline
        spec:
          script: |
            echo "<a href='<+pipeline.executionUrl>'>Pipeline run</a>" > run-link.html
            echo "<+pipeline.executionUrl>" > run-link.txt
      outputVariables:
        - name: RUN_URL
          type: String
          value: <+pipeline.executionUrl>

Saving it as a variable for later steps or stages

Output variable: the outputVariables block above lets later steps read it as <+execution.steps.Save_run_link.output.outputVariables.RUN_URL>. Across stages, use the full path from the stage, for example <+pipeline.stages.StageName.spec.execution.steps.Save_run_link.output.outputVariables.RUN_URL>.
Env var for a script or container: set an environment variable to <+pipeline.executionUrl> on the step, and the script can use $RUN_URL.
Pipeline variable: you can't define a pipeline variable whose default is the run link, because the run doesn't exist yet when variables are set. Use the expression directly or an output variable.

Handing it to another AI

Pass the expression as input where the AI is invoked. For example, in an HTTP step body or a script that calls your model, write {"run_url": "<+pipeline.executionUrl>"} or put it in the prompt text. Harness replaces the expression with the real URL before the step runs.

Two caveats:

The URL is only complete once the run exists, so it works in any step but not in pre-run input defaults.
If you're on the new Harness 3.0 syntax, the equivalent should be ${{ pipeline.execution_url }}, following their <+camelCase> to ${{ snake_case }} mapping.

If you paste the step where you want to use it, I can write the exact YAML for it.

Okay, so also, okay, the other AI says, hey, can you get me the text of harness execution details page, including pipeline name, execution ID, browser URL, branch, commit information if visible, as well as documentation or example in the repository showing runtime expressions for pipeline execution ID, execution URL, codebase branch, codebase commit SHA, and so yeah, let's see if we can get all that easily from like the harness pipeline. And by the way, we are not using harness.io, like the really cloud-based version. We were using like more harness, I think, just like in the style of just like enterprise. So, all right, thank you.

Self-managed Harness uses the same expressions as SaaS. The pipeline can write all of this out itself, so the other AI doesn't need to scrape the execution page. I haven't run this against your instance. I can't reach it from here, and the codebase expressions are from memory plus the ones I saw in the docs.

Drop this in as a Shell Script step. It writes a text file and a JSON file the other AI can read:

yaml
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

The commit message can contain quotes or newlines that break the JSON. If that matters, leave it out of the JSON or read it from git inside the step instead.

Things to check on your instance

Browser URL: <+pipeline.executionUrl> is built from your instance's configured base URL. In a self-managed install, confirm the link opens at your own hostname rather than an internal or default one.
Codebase expressions: the <+codebase.*> values only resolve in a CI stage with a codebase configured, and only after the clone step. In a CD-only stage, or one with no codebase, they come back null.
Branch versus tag or PR builds: for tag or PR builds <+codebase.branch> can be empty. Use <+codebase.sourceBranch> and <+codebase.targetBranch> for PRs.
Remote pipelines: if the pipeline YAML itself lives in Git, <+pipeline.branch> and <+pipeline.repo> give the pipeline's own repo and branch, which can differ from the codebase.
Where the expressions work: to see everything available for a given spot, type <+ in any field and use the autocomplete. The Harness expressions reference doc in your self-managed docs lists them too.

Getting the execution details page text itself

The rendered page isn't something a step can fetch. If the other AI really needs the full run detail (stages, statuses, timings), call the pipeline execution API against your own base URL, for example /pipeline/api/pipelines/execution/v2/<+pipeline.executionId> with an x-api-key header from a Harness secret. I'd check the exact path in your version's API docs first.

For handing off, attach run-context.txt as a pipeline artifact or pass its contents in the AI call's input. If you share how the other AI gets invoked (HTTP step, script, or a connector), I can wire that part up.


