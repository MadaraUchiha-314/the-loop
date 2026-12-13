import { readdirSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitepress";
import { withMermaid } from "vitepress-plugin-mermaid";

// srcDir is docs/ itself; this file sits in docs/.vitepress/.
const docsRoot = dirname(dirname(fileURLToPath(import.meta.url)));

// The per-work-item spec artifacts are part of the site too (PR #71 discussion:
// https://github.com/MadaraUchiha-314/the-loop/pull/71). The sidebar for docs/specs/
// is generated from the filesystem so new work items appear automatically — no manual
// nav upkeep. Files are ordered by the loop's own phase order.
const SPEC_FILE_ORDER = [
  ["brainstorm", "Brainstorm"],
  ["requirements", "Requirements"],
  ["bugfix", "Bugfix"],
  ["design", "Design"],
  ["tasks", "Tasks"],
  // Retired by issue-365 — kept so the logs of work items that predate that
  // change stay browsable; nothing writes a new one.
  ["execution-log", "Execution log"],
];

function issueNumber(dir: string): number {
  const m = dir.match(/(\d+)$/);
  return m ? Number(m[1]) : Number.MAX_SAFE_INTEGER;
}

function specSidebarGroups() {
  const specsDir = join(docsRoot, "specs");
  const dirs = readdirSync(specsDir)
    .filter((d) => statSync(join(specsDir, d)).isDirectory())
    .sort((a, b) => issueNumber(a) - issueNumber(b));

  return dirs.map((dir) => {
    const present = new Set(
      readdirSync(join(specsDir, dir))
        .filter((f) => f.endsWith(".md"))
        .map((f) => f.replace(/\.md$/, "")),
    );
    const items = SPEC_FILE_ORDER.filter(([slug]) => present.has(slug)).map(([slug, text]) => ({
      text,
      link: `/specs/${dir}/${slug}`,
    }));
    return { text: dir, collapsed: true, items };
  });
}

const operatingModelItems = [
  { text: "Overview", link: "/operating-model/" },
  { text: "Workflow", link: "/operating-model/reference/workflow" },
  { text: "Context", link: "/operating-model/reference/context" },
  { text: "Onboarding", link: "/operating-model/reference/onboarding" },
  { text: "Instructions", link: "/operating-model/reference/instructions" },
  { text: "Design artifacts", link: "/operating-model/reference/design-artifacts" },
  { text: "Quizzes", link: "/operating-model/reference/quiz" },
  { text: "Reviewing", link: "/operating-model/reference/reviewing" },
  { text: "Security", link: "/operating-model/reference/security" },
  { text: "Tooling", link: "/operating-model/reference/tooling" },
  { text: "Testing", link: "/operating-model/reference/testing" },
  { text: "Minimalism", link: "/operating-model/reference/minimalism" },
  { text: "Token economy", link: "/operating-model/reference/token-economy" },
  { text: "Collaboration", link: "/operating-model/reference/collaboration" },
  { text: "Observability", link: "/operating-model/reference/observability" },
  { text: "Automation", link: "/operating-model/reference/automation" },
];

const capabilitiesItems = [
  { text: "Overview", link: "/capabilities/capabilities" },
  { text: "Spec workflow", link: "/capabilities/spec-workflow" },
  { text: "Review loop", link: "/capabilities/review-loop" },
  { text: "Capability docs", link: "/capabilities/capability-docs" },
  { text: "Distribution", link: "/capabilities/distribution" },
  { text: "CLI", link: "/capabilities/cli" },
  { text: "SDK", link: "/capabilities/sdk" },
  { text: "Webhook triggers", link: "/capabilities/webhook-triggers" },
  { text: "Interactive sessions", link: "/capabilities/interactive-sessions" },
  { text: "Standing sessions", link: "/capabilities/standing-sessions" },
  { text: "Observability", link: "/capabilities/observability" },
  { text: "Channels", link: "/capabilities/channels" },
  { text: "Testing & contracts", link: "/capabilities/testing-and-contracts" },
  { text: "Design artifacts", link: "/capabilities/design-artifacts" },
  { text: "Release & publishing", link: "/capabilities/release-publishing" },
  { text: "Documentation", link: "/capabilities/documentation" },
  { text: "Token economy", link: "/capabilities/token-economy" },
  { text: "Writing style", link: "/capabilities/writing-style" },
  { text: "Prompts & strings", link: "/capabilities/prompts-and-strings" },
  { text: "Code walkthrough", link: "/capabilities/code-walkthrough" },
];

// The CLI is documented as a product in its own right (issue-117): an onboarding path,
// then one page per command. Before this it was a single generated page copied from
// cli/README.md, which is why three shipped commands had no documentation at all.
const cliSidebar = [
  {
    text: "the-loop CLI",
    items: [
      { text: "Overview", link: "/cli/" },
      { text: "Installation", link: "/cli/installation" },
      { text: "Getting started", link: "/cli/getting-started" },
      { text: "Concepts", link: "/cli/concepts" },
      { text: "State on disk", link: "/cli/state" },
      { text: "The control-plane service", link: "/cli/service" },
      { text: "Keeping it running", link: "/cli/supervision" },
      { text: "The webhook receiver", link: "/cli/receiver" },
      { text: "Running several instances", link: "/cli/instances" },
    ],
  },
  {
    text: "Commands",
    items: [
      { text: "Overview", link: "/cli/commands/" },
      { text: "start", link: "/cli/commands/start" },
      { text: "stop", link: "/cli/commands/stop" },
      { text: "status", link: "/cli/commands/status" },
      { text: "restart", link: "/cli/commands/restart" },
      { text: "sessions", link: "/cli/commands/sessions" },
      { text: "checkpoint", link: "/cli/commands/checkpoint" },
      { text: "standing", link: "/cli/commands/standing" },
      { text: "instances", link: "/cli/commands/instances" },
      { text: "ask", link: "/cli/commands/ask" },
      { text: "wait", link: "/cli/commands/wait" },
      { text: "walkthrough", link: "/cli/commands/walkthrough" },
      { text: "comment", link: "/cli/commands/comment" },
      { text: "ticket", link: "/cli/commands/ticket" },
      { text: "handoff", link: "/cli/commands/handoff" },
      { text: "pr", link: "/cli/commands/pr" },
      { text: "add-collaborator", link: "/cli/commands/add-collaborator" },
      { text: "remove-collaborator", link: "/cli/commands/remove-collaborator" },
      { text: "channels", link: "/cli/commands/channels" },
      { text: "events", link: "/cli/commands/events" },
      { text: "check", link: "/cli/commands/check" },
      { text: "graph", link: "/cli/commands/graph" },
      { text: "hooks", link: "/cli/commands/hooks" },
      { text: "critic", link: "/cli/commands/critic" },
      { text: "diagnose", link: "/cli/commands/diagnose" },
      { text: "scenarios", link: "/cli/commands/scenarios" },
      { text: "instructions", link: "/cli/commands/instructions" },
      { text: "install", link: "/cli/commands/install" },
      { text: "upgrade", link: "/cli/commands/upgrade" },
      { text: "migrate-config", link: "/cli/commands/migrate-config" },
      { text: "models", link: "/cli/commands/models" },
    ],
  },
  {
    text: "Extending",
    items: [
      { text: "Adding a command", link: "/cli/extending" },
      { text: "Adding a hook", link: "/cli/hooks" },
      { text: "Hooking the lifecycle", link: "/cli/lifecycle-hooks" },
      { text: "Bringing your own graph", link: "/cli/graphs" },
    ],
  },
];

// The SDK is the third way to run the same code (issue-212): the CLI, the standalone
// service, and the-loop imported into somebody else's process. It gets its own section
// rather than a page under /cli/, because its reader is a developer embedding a library,
// not an operator running a command.
const sdkSidebar = [
  {
    text: "Python SDK",
    items: [
      { text: "Overview", link: "/sdk/" },
      { text: "Embedding in FastAPI", link: "/sdk/embedding" },
      { text: "Environment expectations", link: "/sdk/environment" },
      { text: "API reference", link: "/sdk/reference" },
    ],
  },
];

// Configuration is a top-level section, split by area — the shape of https://vite.dev/config/
// that issue-117 asked for. Every option on the CLI pages is checked against
// .the-loop/cli-config.schema.json by cli/tests/test_docs_parity.py, in both directions.
const configSidebar = [
  {
    text: "Configuration",
    items: [
      { text: "Configuring the-loop", link: "/config/" },
      { text: "Harness config", link: "/config/harness-config" },
    ],
  },
  {
    text: "CLI config",
    items: [
      { text: "Configuring the CLI", link: "/config/cli/" },
      { text: "Instance options", link: "/config/cli/instance-options" },
      { text: "Repositories", link: "/config/cli/repositories-options" },
      { text: "Harnesses, models and effort", link: "/config/cli/harnesses-options" },
      { text: "Webhook options", link: "/config/cli/webhook-options" },
      { text: "Routing options", link: "/config/cli/routing-options" },
      { text: "Graphs", link: "/config/cli/graphs-options" },
      { text: "Lifecycle hooks", link: "/config/cli/hooks-options" },
      { text: "Standing-session options", link: "/config/cli/standing-sessions-options" },
      { text: "Critic options", link: "/config/cli/critics-options" },
      { text: "Polling options", link: "/config/cli/polling-options" },
      { text: "Integrations options", link: "/config/cli/integrations-options" },
      { text: "Channels options", link: "/config/cli/channels-options" },
      { text: "Service options", link: "/config/cli/service-options" },
      { text: "Observability options", link: "/config/cli/observability-options" },
      { text: "Self-diagnosis options", link: "/config/cli/self-diagnosis-options" },
    ],
  },
];

const developerSidebar = [
  {
    text: "Developer documentation",
    items: [
      { text: "Architecture", link: "/architecture/architecture" },
      { text: "Contributing", link: "/contributing" },
    ],
  },
  { text: "Operating model", collapsed: true, items: operatingModelItems },
  { text: "Capabilities", collapsed: true, items: capabilitiesItems },
  {
    text: "Decisions",
    collapsed: true,
    items: [{ text: "Decision log", link: "/decisions/decisions" }],
  },
  // Learnings moved under docs/ in issue-224 (now the fixed convention), which put them
  // inside this site's srcDir. Listed rather than excluded: the whole point of checking
  // learnings in is that a human reads them, and an unlisted page is one nobody finds.
  {
    text: "Learnings",
    collapsed: true,
    items: [{ text: "Learnings index", link: "/learnings/learnings" }],
  },
  {
    text: "Specs",
    collapsed: true,
    items: [{ text: "Overview", link: "/specs/" }, ...specSidebarGroups()],
  },
  {
    text: "Reports",
    collapsed: true,
    items: [
      { text: "Overview", link: "/reports/" },
      { text: "GitHub queries", link: "/reports/gh-queries" },
      { text: "Vendor SDKs vs. binaries", link: "/reports/vendor-sdk-analysis" },
      { text: "Status labels & dashboards", link: "/reports/labels-and-dashboards" },
      { text: "Is harness-config.yaml required?", link: "/reports/harness-config-audit" },
      { text: "The architecture of the-loop (CLI)", link: "/reports/cli-architecture-survey" },
    ],
  },
];

const config = defineConfig({
  title: "the-loop",
  description: "The loop for everything! An opinionated PDLC harness for Claude Code and Cursor.",
  // Served from https://<owner>.github.io/the-loop/ by the gh-pages deploy workflow.
  base: "/the-loop/",
  cleanUrls: true,
  lastUpdated: true,

  // The mark (issue-398): the SVG favicon follows the OS scheme by its own media rule;
  // the apple-touch icon is the raster the design folder's screenshot script renders.
  // `head` is not base-prefixed by VitePress, so the paths carry it.
  head: [
    ["link", { rel: "icon", href: "/the-loop/favicon.svg", type: "image/svg+xml" }],
    ["link", { rel: "apple-touch-icon", href: "/the-loop/apple-touch-icon.png" }],
  ],

  // docs/decisions and docs/capabilities carry a handful of links out to cli/README.md
  // and skills/the-loop/SKILL.md — real files, but outside this site's srcDir (docs/).
  // Rather than rewrite the canonical docs to route around the site's scope, dead-link
  // checking is disabled — those files remain readable straight from the repository
  // either way.
  ignoreDeadLinks: true,

  markdown: {
    // GitHub highlights ```gitignore fences; Shiki has no such grammar and warns on every
    // build that it is falling back to plain text. The fence label is worth keeping — it
    // says what the block *is*, on both renderers — so alias it to the closest grammar
    // instead of relabelling the block.
    languageAlias: { gitignore: "ini" },

    // The docs (especially docs/specs/**) are written for GitHub-flavoured Markdown and
    // are full of angle-bracket PLACEHOLDER tokens in prose — `<session-id>`, `<slug>`,
    // `<phase>`, `<id>` — not real HTML (markdownlint's MD033 is off for the same
    // reason). VitePress compiles Markdown as a Vue template, which is far stricter than
    // GitHub's renderer and treats a bare `<session-id>` as an unclosed HTML tag,
    // breaking the build. Disabling raw-HTML passthrough makes markdown-it escape those
    // tokens to literal text (exactly how GitHub renders them). No page authors genuine
    // inline HTML in prose — real diagrams use ```mermaid fences, which are unaffected —
    // so nothing is lost, and future specs can't break the docs deploy with a stray
    // `<placeholder>`.
    html: false,

    // The same Vue-template strictness reads `{{…}}` inside inline code as an
    // interpolation and fails the build (docs/operating-model/reference/quiz.md
    // documents `{{…}}` placeholders). Fenced blocks already carry `v-pre`; give inline
    // code the same, so a code span is always literal text, as on GitHub.
    config(md) {
      const codeInline = md.renderer.rules.code_inline!;
      md.renderer.rules.code_inline = (...args) =>
        codeInline(...args).replace(/^<code/, "<code v-pre");
    },
  },

  themeConfig: {
    // One file per theme rather than the self-switching SVG: the site's own theme toggle
    // is what should drive the mark here, not the OS scheme.
    logo: { light: "/logo-light.svg", dark: "/logo-dark.svg", alt: "the-loop" },
    nav: [
      { text: "Guide", link: "/guide/what-is-the-loop" },
      { text: "CLI", link: "/cli/", activeMatch: "^/cli/" },
      { text: "SDK", link: "/sdk/", activeMatch: "^/sdk/" },
      { text: "Config", link: "/config/", activeMatch: "^/config/" },
      { text: "Reference", link: "/reference/commands" },
      {
        text: "Developer",
        items: [
          { text: "Architecture", link: "/architecture/architecture" },
          { text: "Capabilities", link: "/capabilities/capabilities" },
          { text: "Decisions", link: "/decisions/decisions" },
          { text: "Learnings", link: "/learnings/learnings" },
          { text: "Operating model", link: "/operating-model/" },
          { text: "Specs", link: "/specs/" },
          { text: "Reports", link: "/reports/" },
          { text: "Contributing", link: "/contributing" },
        ],
      },
    ],

    sidebar: {
      "/guide/": [
        {
          text: "Guide",
          items: [
            { text: "What is the-loop?", link: "/guide/what-is-the-loop" },
            { text: "Installation", link: "/guide/installation" },
            { text: "Onboarding", link: "/guide/onboarding" },
            { text: "Quickstart", link: "/guide/quickstart" },
            { text: "How it works", link: "/guide/how-it-works" },
            { text: "Slack integration", link: "/guide/slack" },
            { text: "Moving to a gateway", link: "/guide/gateway" },
          ],
        },
      ],

      "/cli/": cliSidebar,
      "/sdk/": sdkSidebar,
      "/config/": configSidebar,

      "/reference/": [
        {
          text: "Reference",
          items: [
            { text: "Plugin commands", link: "/reference/commands" },
            { text: "Configuration", link: "/config/" },
            { text: "CLI commands", link: "/cli/commands/" },
            { text: "Python SDK", link: "/sdk/reference" },
          ],
        },
      ],

      "/architecture/": developerSidebar,
      "/capabilities/": developerSidebar,
      "/decisions/": developerSidebar,
      "/learnings/": developerSidebar,
      "/operating-model/": developerSidebar,
      "/specs/": developerSidebar,
      "/reports/": developerSidebar,
      "/contributing": developerSidebar,
    },

    socialLinks: [{ icon: "github", link: "https://github.com/MadaraUchiha-314/the-loop" }],

    search: {
      provider: "local",
    },

    editLink: {
      pattern: "https://github.com/MadaraUchiha-314/the-loop/edit/main/docs/:path",
      text: "Edit this page on GitHub",
    },

    footer: {
      message: "Released under the MIT License.",
      copyright: "Copyright © MadaraUchiha-314",
    },
  },
});

// The docs draw their diagrams as ```mermaid fences, which GitHub renders natively but
// VitePress alone shows as code (issue-490). `withMermaid` renders each fence in the
// browser as an SVG that follows the site's light/dark toggle.
export default withMermaid(config);
