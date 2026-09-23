/*
 * The prompt under each question on a framework section page: the question
 * put the way an AI model should be asked it, kept to be copied into one. The
 * markup is in templates/partials/framework_question.html.
 *
 * Out of the way until asked for. The link under the question reads "Show
 * prompt" when there is one - which shows it, with a button that copies it -
 * or "Enter prompt" when there is none, which opens a box to write it in.
 * Clicking a prompt that is showing opens the same box, to change it.
 *
 * The box saves only when told to: the check beside it, or Ctrl/Cmd+Enter.
 * Enter is a line break, because a prompt can run to paragraphs, and Escape
 * puts back what was there. Clicking elsewhere leaves the box open with its
 * words in it - a long prompt is often written with something else on screen
 * to copy from. Closing it goes back to how things were before it opened: a
 * prompt written from "Enter prompt" is put away behind "Show prompt", and one
 * changed while showing stays showing.
 *
 * Saving posts the whole prompt to `url` and then shows what the server says
 * it stored - trimmed at the ends, line breaks kept - so the page never shows
 * a prompt the database does not hold. An emptied prompt stores nothing, and
 * the link goes back to "Enter prompt".
 *
 * Leaving the page with a box open and changed saves what is in it, by a
 * request sent with `keepalive`, which outlives the page - rather than lose a
 * prompt because the check was never clicked. Unless it has been emptied: a
 * prompt is only ever cleared on purpose, with the check.
 */

// How long the copy button shows a tick after copying.
const COPIED_SHOWN_MS = 1500;

function promptBox({ url, value }) {
  return {
    value,
    draft: value,
    // Whether the prompt - or, while it is being written, its box - is showing.
    open: false,
    // Whether it was showing when the box opened, which is how the box leaves it.
    wasOpen: false,
    editing: false,
    saving: false,
    copied: false,
    copiedTimer: 0,
    error: '',

    init() {
      window.addEventListener('pagehide', () => {
        const draft = this.draft.trim();
        if (this.editing && draft && draft !== this.value) sendPrompt(url, draft, { keepalive: true });
      });
    },

    toggle() {
      this.open = !this.open;
      this.error = '';
    },

    edit() {
      if (this.editing) return;
      this.wasOpen = this.open;
      this.draft = this.value;
      this.error = '';
      this.open = true;
      this.editing = true;
      this.$nextTick(() => {
        const box = this.$refs.box;
        box.focus();
        box.setSelectionRange(box.value.length, box.value.length);
        // Sizes the box to the prompt it opens with, in browsers that need
        // static/js/autogrow.js to do it.
        box.dispatchEvent(new Event('input', { bubbles: true }));
      });
    },

    keydown(event) {
      // Enter also confirms a character in an input method; that one is not a save.
      if (event.isComposing) return;
      if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        this.save();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        this.close();
      }
    },

    // The focus goes to whatever now stands where the box was: the prompt, the
    // link that shows it, or - if there is none - the link to enter one.
    close() {
      this.editing = false;
      this.error = '';
      this.open = this.wasOpen && Boolean(this.value);
      this.$nextTick(() => {
        const { display, toggle, enter } = this.$refs;
        (this.open ? display : this.value ? toggle : enter).focus();
      });
    },

    async save() {
      if (!this.editing || this.saving) return;
      const draft = this.draft.trim();
      if (draft === this.value) {
        this.close();
        return;
      }

      this.saving = true;
      try {
        const response = await sendPrompt(url, draft);
        const body = await response.json().catch(() => ({}));
        if (!response.ok) {
          // The box stays open with the prompt in it, so nothing written is lost.
          this.error = typeof body.detail === 'string' ? body.detail : 'Could not save - try again.';
          return;
        }
        this.value = body.prompt ?? draft;
        this.close();
      } catch {
        this.error = 'Could not reach the server - try again.';
      } finally {
        this.saving = false;
      }
    },

    async copy() {
      try {
        await navigator.clipboard.writeText(this.value);
      } catch {
        // The Clipboard API is missing outside a secure context - the app
        // opened by address from another machine rather than as localhost -
        // and can be refused outright. The older way works in both.
        if (!copyBySelecting(this.value)) {
          this.error = 'Could not copy - open the prompt and copy it from there.';
          return;
        }
      }
      this.error = '';
      this.copied = true;
      clearTimeout(this.copiedTimer);
      this.copiedTimer = setTimeout(() => {
        this.copied = false;
      }, COPIED_SHOWN_MS);
    },
  };
}

function sendPrompt(url, prompt, options = {}) {
  return fetch(url, { method: 'POST', body: new URLSearchParams({ prompt }), ...options });
}

// Copies by selecting the text in an unseen box and asking for a copy, then
// hands the focus back to wherever it was. Whether it worked.
function copyBySelecting(text) {
  const focused = document.activeElement;
  const scratch = document.createElement('textarea');
  scratch.value = text;
  scratch.readOnly = true;
  Object.assign(scratch.style, { position: 'fixed', top: '0', opacity: '0' });
  document.body.append(scratch);
  scratch.select();
  let copied = false;
  try {
    copied = document.execCommand('copy');
  } catch {
    // Reported as not copied.
  }
  scratch.remove();
  focused?.focus({ preventScroll: true });
  return copied;
}
