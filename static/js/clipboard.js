/*
 * Putting text on the clipboard, for the copy buttons on a framework section
 * page: each prompt's own (static/js/prompts.js), and those that copy a
 * section's or a heading's prompts at once (static/js/copy-prompts.js).
 *
 * `copyText` takes the text, or a promise of it - the copy buttons fetch what
 * they copy from the server when clicked - and says whether it was copied. A
 * promise that rejects rejects `copyText` with it, so the caller can tell a
 * fetch that failed from a clipboard that would not take the text.
 *
 * Browsers only let a page write to the clipboard in answer to a click, and
 * Safari forgets the click as soon as the page waits for anything. So a promise
 * goes to the clipboard as it is, in a ClipboardItem - which Safari lets resolve
 * after the click - and only once that is refused is the text waited for and
 * written the usual way. Outside a secure context - the app opened by address
 * from another machine rather than as localhost - there is no Clipboard API at
 * all, and the oldest way, selecting the text and asking for a copy, still
 * works in most browsers.
 */

// How long a copy button shows a tick after copying.
const COPIED_SHOWN_MS = 1500;

async function copyText(text) {
  if (typeof text !== 'string' && window.ClipboardItem && navigator.clipboard?.write) {
    try {
      const blob = text.then((value) => new Blob([value], { type: 'text/plain' }));
      await navigator.clipboard.write([new ClipboardItem({ 'text/plain': blob })]);
      return true;
    } catch {
      // Tried the other ways below - or, if the text never came, rejected there.
    }
  }

  const value = await text;
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    return copyBySelecting(value);
  }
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
