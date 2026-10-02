/*
 * The buttons on a business analysis's section page that copy its prompts at
 * once - the whole section's at the top, one heading's on each heading - as a
 * single message for an AI model that names the company. The markup is
 * `copy_prompts_button` in templates/_macros.html.
 *
 * The message is the server's (app/services/combined_prompt.py), fetched from
 * `url` when the button is clicked rather than when the page loaded, so a
 * prompt changed a moment ago, a question just added, a heading renamed are
 * all in it.
 *
 * A tick for a moment once it is copied. If it is not, a note under the button
 * says why: what the server said, if it refused, or - when the browser would
 * not take the text - a link to the message as a page of plain text, to copy
 * from there. The note goes with the next click anywhere, or Escape.
 */

function copyPrompts(url) {
  return {
    url,
    copying: false,
    copied: false,
    copiedTimer: 0,
    error: '',
    // Whether the browser refused the copy, rather than the server the prompts.
    refused: false,

    async copy() {
      if (this.copying) return;
      this.copying = true;
      this.dismiss();
      try {
        if (await copyText(fetchPrompts(url))) {
          this.copied = true;
          clearTimeout(this.copiedTimer);
          this.copiedTimer = setTimeout(() => {
            this.copied = false;
          }, COPIED_SHOWN_MS);
        } else {
          this.refused = true;
          this.error = 'Could not copy to the clipboard.';
        }
      } catch (error) {
        this.error = error.message;
      } finally {
        this.copying = false;
      }
    },

    dismiss() {
      this.error = '';
      this.refused = false;
    },
  };
}

// The message as text, or an Error saying - in words for the page - why not.
async function fetchPrompts(url) {
  let response;
  try {
    response = await fetch(url);
  } catch {
    throw new Error('Could not reach the server - try again.');
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Could not get the prompts - try again.');
  }
  return response.text();
}
