/*
 * Claude answering a business analysis's questions in their boxes, on a
 * section page. The work is the server's (app/services/claude_answers.py),
 * done in the background; this starts it, follows it and shows it.
 *
 * The buttons (`claude_button` in templates/_macros.html) start a run: the
 * section's empty questions, a heading's, or one question - which, when it has
 * an answer, asks for a second click before replacing it.
 *
 * The `claude` store follows the analysis's runs, asking the server how they
 * are going (`data-claude-status`) about once a second while one is under way,
 * and not at all otherwise. Every question row reads from it: while Claude has
 * a question in hand its box makes way for what Claude is doing, then for the
 * answer as far as it has been written; once the server has saved the answer,
 * the store hands it to the box (a `claude-answer` event, static/js/answers.js)
 * and the box comes back with it in. A question Claude could not answer says
 * why beneath its box until the note is dismissed.
 *
 * A card in the corner says what each run started or watched from this page is
 * doing, and once it is done how it went and what it read - which is most of
 * what it cost. A run that answered everything it was asked closes its card
 * after a few seconds; one that stopped short or failed keeps it until it is
 * closed, and only the last few show. Closed cards and dismissed notes are
 * remembered for the browser tab, so they stay closed on the analysis's other
 * pages; nothing else is kept here, since the server holds the runs.
 *
 * Coming back to a page mid-run picks the run up where it is. An answer saved
 * before the page loaded is in the page already, so only those saved while it
 * is open are handed to their boxes.
 */

const CLAUDE_POLL_MS = 1000;
const CLAUDE_FORGOTTEN_KEY = 'claude-forgotten';
// How long the card of a run that answered everything stays, and how many show at once.
const CLAUDE_DONE_SHOWN_MS = 10_000;
const CLAUDE_CARDS = 3;

document.addEventListener('alpine:init', () => {
  Alpine.store('claude', {
    url: '',
    stopUrl: '',
    runs: [],
    // Question id -> where it has got to in the latest run to ask about it.
    questions: {},
    // `run:question` for each saved answer already in its box.
    seen: new Set(),
    // Runs this page has seen under way, whose cards it shows.
    watched: new Set(),
    // Cards closed and notes dismissed: run ids, and `run:question`.
    forgotten: new Set(),
    loaded: false,
    timer: 0,

    init() {
      const holder = document.querySelector('[data-claude-status]');
      if (!holder) return;
      this.url = holder.dataset.claudeStatus;
      this.stopUrl = holder.dataset.claudeStop;
      try {
        this.forgotten = new Set(JSON.parse(sessionStorage.getItem(CLAUDE_FORGOTTEN_KEY) || '[]'));
      } catch {
        // Storage refused (a private window, say): nothing is remembered.
      }
      this.refresh();
    },

    async refresh() {
      clearTimeout(this.timer);
      let body;
      try {
        const response = await fetch(this.url);
        if (!response.ok) throw new Error(response.statusText);
        body = await response.json();
      } catch {
        // Missed one: try again a little later, if anything is still running.
        if (this.running()) this.timer = setTimeout(() => this.refresh(), CLAUDE_POLL_MS * 3);
        return;
      }

      const questions = {};
      for (const [id, progress] of Object.entries(body.questions)) {
        const key = `${progress.run}:${id}`;
        if (progress.state === 'saved' && !this.seen.has(key)) {
          this.seen.add(key);
          if (this.loaded) {
            window.dispatchEvent(
              new CustomEvent('claude-answer', {
                detail: { question: Number(id), answer: progress.text, html: progress.html },
              }),
            );
          }
        }
        if (!this.forgotten.has(key)) questions[id] = progress;
      }
      for (const run of body.runs) {
        if (run.state === 'running') {
          this.watched.add(run.id);
        } else if (this.watched.has(run.id) && this.isRunning(run.id) && run.answered === run.count) {
          // Just finished, every question answered: nothing to act on, so
          // its card goes by itself. One that stopped short stays until closed.
          setTimeout(() => this.close(run), CLAUDE_DONE_SHOWN_MS);
        }
      }
      this.questions = questions;
      this.runs = body.runs;
      this.loaded = true;
      if (this.running()) this.timer = setTimeout(() => this.refresh(), CLAUDE_POLL_MS);
    },

    // Starts the run `url` asks for. Hands back { run } or { error }.
    async start(url) {
      let response;
      try {
        response = await fetch(url, { method: 'POST' });
      } catch {
        return { error: 'Could not reach the server - try again.' };
      }
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        return { error: typeof body.detail === 'string' ? body.detail : 'Could not start Claude - try again.' };
      }
      // Shown waiting at once, rather than once the server is first asked.
      this.watched.add(body.run);
      this.runs = [
        ...this.runs,
        { id: body.run, state: 'running', status: 'Starting', count: body.questions.length, answered: 0, usage: {} },
      ];
      for (const id of body.questions) {
        this.questions[id] = { run: body.run, state: 'queued', text: '', html: null, note: null };
      }
      this.refresh();
      return { run: body.run };
    },

    async stop(run) {
      try {
        await fetch(this.stopUrl.replace('RUN', run.id), { method: 'POST' });
      } finally {
        this.refresh();
      }
    },

    running() {
      return this.runs.some((run) => run.state === 'running');
    },

    isRunning(runId) {
      return this.runs.some((run) => run.id === runId && run.state === 'running');
    },

    question(id) {
      return this.questions[id] ?? null;
    },

    busy(id) {
      const progress = this.questions[id];
      return Boolean(progress) && (progress.state === 'queued' || progress.state === 'writing');
    },

    noted(id) {
      return Boolean(this.questions[id]?.note) && !this.busy(id);
    },

    // What a question waiting for Claude says Claude is doing.
    doing(id) {
      const progress = this.questions[id];
      if (!progress) return '';
      if (progress.state === 'writing') return 'Writing…';
      const others = Object.values(this.questions);
      if (others.some((other) => other.run === progress.run && other.state === 'writing')) {
        return 'Waiting its turn…';
      }
      const run = this.runs.find((candidate) => candidate.id === progress.run);
      return `${run?.status || 'Starting'}…`;
    },

    dismiss(id) {
      const progress = this.questions[id];
      if (!progress) return;
      this.forget(`${progress.run}:${id}`);
      delete this.questions[id];
    },

    // The cards: the last few runs this page has watched, until closed.
    shown() {
      return this.runs.filter((run) => this.watched.has(run.id) && !this.forgotten.has(run.id)).slice(-CLAUDE_CARDS);
    },

    close(run) {
      this.forget(run.id);
    },

    headline(run) {
      const one = run.count === 1;
      if (run.state === 'running') return one ? 'Claude is answering a question' : `Claude is answering ${run.count} questions`;
      if (run.state === 'failed') return 'Claude could not answer';
      if (run.state === 'stopped') return `Stopped, with ${run.answered} of ${run.count} answered`;
      if (run.answered === run.count) return one ? 'Claude answered the question' : `Claude answered all ${run.count}`;
      return `Claude answered ${run.answered} of ${run.count}`;
    },

    detail(run) {
      if (run.state === 'running') return `${run.status}…`;
      if (run.state === 'failed') return run.error;
      const usage = run.usage;
      const read = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens;
      const parts = [`Read ${tokens(read)} tokens and wrote ${tokens(usage.output_tokens)}`];
      if (usage.searches) parts.push(`${usage.searches} ${usage.searches === 1 ? 'search' : 'searches'}`);
      if (usage.pages_read) parts.push(`${usage.pages_read} ${usage.pages_read === 1 ? 'page' : 'pages'} read`);
      return parts.join(' · ');
    },

    forget(key) {
      this.forgotten.add(key);
      try {
        sessionStorage.setItem(CLAUDE_FORGOTTEN_KEY, JSON.stringify([...this.forgotten].slice(-200)));
      } catch {
        // Not remembered past this page.
      }
    },
  });
});

// 52,300 as "52K", the way the card counts tokens.
function tokens(count) {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`;
  if (count >= 1000) return `${Math.round(count / 1000)}K`;
  return String(count);
}

// A button that starts Claude on some questions: x-data="claudeButton({ url, replaces, question })".
function claudeButton({ url, replaces = false, question = null }) {
  return {
    error: '',
    starting: false,
    // Asked once to replace an answer, and waiting for the second click.
    confirming: false,
    run: null,

    get working() {
      const store = Alpine.store('claude');
      return this.starting || (this.run !== null && store.isRunning(this.run)) || (question !== null && store.busy(question));
    },

    async ask(button) {
      if (this.working) return;
      this.error = '';
      const answered = button.closest('[data-question]')?.querySelector('[data-answer-filled]');
      if (replaces && answered && !this.confirming) {
        this.confirming = true;
        return;
      }
      this.confirming = false;
      this.starting = true;
      const result = await Alpine.store('claude').start(url);
      this.starting = false;
      if (result.error) this.error = result.error;
      else this.run = result.run;
    },

    dismiss() {
      this.error = '';
      this.confirming = false;
    },
  };
}
