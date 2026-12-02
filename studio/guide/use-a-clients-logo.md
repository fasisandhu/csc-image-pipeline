# Use a client's logo

A client mockup can show the client's own logo on the garment, so they can see their idea before they order. Studio keeps the file on this PC and checks every image's logo against it.

## 1. Only in a client mockup

On **Create image**, answer **What is this for?** with **Client mockup**, then pick **Design** under Decoration. The **Upload a logo** tile appears next to the sample designs. Website samples never use a client's logo: they use our invented sample brands.

## 2. The client's name and file

Press **Upload a logo**. Type the **Client name** as the client writes it, up to {{clients.name_max}} characters, choose the **Logo file** and press **Upload**.

- Studio takes an SVG, PDF, PNG or JPG file, up to {{clients.max_mb}} MB.
- A vector file (SVG or PDF) is best. Ask the client for one whenever you can.
- Reading the logo makes one small AI call, to read its text.

## 3. Check the text Studio read

The logo card shows the logo as Studio will use it, and the text it read under **What the logo says**.

- Fix anything it read wrong, letter for letter: every image's logo is checked against this text. Trademark signs (™ ℠ ® ©) are left out of the check.
- If the logo has no words, tick **This logo has no text**.
- For a PDF, compare the two pictures and tick **The preview matches the PDF**.
- Press **Confirm logo**. The logo then joins the designs, with the client's name on its tile. A confirmed logo never changes: to correct one, upload the file again.

Press **Later** to finish the check another time; the upload waits under **Waiting for your check**. A logo is never used on an image until it is confirmed.

## 4. The warnings

Read the notes on the logo card before you confirm:

- **Background:** Studio removed a solid background from the file; check the preview. If it couldn't, ask the client for a transparent PNG or a vector file.
- **Live text:** the SVG's words are drawn with a font on this PC and may not match the client's font. Ask for a file with outlined text.
- **Raster artwork:** a PNG or JPG, or a file with a picture inside it, carries the **Raster artwork** badge. It can still be used, but it is never placed from the file if the image model gets it wrong.
- **Sharpness:** a raster logo below {{clients.min_ppi}} pixels per inch at the size you pick may look soft. The card shows how wide it stays sharp.

## 5. How it is checked

Every image with a client logo gets the same checks as our sample designs: its text, shape, colours and size (see Read the checks). A check that could not be measured counts as not passed.

- If the logo fails, Studio repairs it once and checks it again.
- If it still fails, a vector logo (SVG or PDF) is placed from the client's real file onto the approved reference packshot, for a front packshot with a chest logo.
- If the only problem is the logo's size, and it can be placed that way, Studio skips the repair and places the real file straight away.
- A raster logo is never placed from the file. The image shows **Needs a person**, and that person asks the client for a vector file.

An image whose logo did not pass its check cannot be approved or exported.

## 6. The production note

Every logo card, and the **Your image** card of a shot with a client logo, shows this note:

"{{clients.production_note}}"

A mockup shows how the logo could look, not whether the factory can make it at that size and in that technique. Check with the factory before you promise anything to the client.

## 7. Where the files stay

The client's files stay on this PC, in the `clients` folder. They never go into git or onto the website, and they are sent only to the AI calls that read, draw and check the logo.
