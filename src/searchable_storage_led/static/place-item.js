// Both the cabinet map and Places add inventory to the selected location.
window.openPlaceItemForm = function openPlaceItemForm(locationId, path) {
  const dialog = document.createElement("dialog");
  dialog.className = "place-item-dialog";
  dialog.setAttribute("aria-labelledby", "addItemTitle");
  dialog.setAttribute("aria-describedby", "addItemPath");
  dialog.innerHTML = `<form>
    <h2 id="addItemTitle">Add item</h2><p id="addItemPath"></p>
    <fieldset>
      <label>Item name<input name="item" required autofocus></label>
      <label>Quantity<input name="quantity" type="number" step="any" min="0" required value="1"></label>
    </fieldset>
    <p role="alert"></p><a hidden>Open existing item</a>
    <div class="actions"><button class="secondary" type="button">Cancel</button><button type="submit">Add item</button></div>
  </form>`;
  dialog.querySelector("#addItemPath").textContent = path;
  const form = dialog.querySelector("form");
  const fields = dialog.querySelector("fieldset");
  const cancel = dialog.querySelector("button[type=button]");
  const save = dialog.querySelector("button[type=submit]");
  const errorText = dialog.querySelector("[role=alert]");
  const existing = dialog.querySelector("a");
  cancel.onclick = () => dialog.close();
  dialog.oncancel = event => { if (save.disabled) event.preventDefault(); };
  form.onsubmit = async event => {
    event.preventDefault();
    if (save.disabled) return;
    const name = form.elements.namedItem("item").value.trim();
    const quantity = form.elements.quantity.valueAsNumber;
    existing.hidden = true;
    if (!name || !(quantity > 0)) {
      errorText.textContent = "Enter an item name and a quantity greater than zero.";
      (name ? form.elements.quantity : form.elements.namedItem("item")).focus();
      return;
    }
    fields.disabled = cancel.disabled = save.disabled = true;
    save.textContent = "Adding…";
    errorText.textContent = "";
    try {
      const response = await fetch(`/locations/${encodeURIComponent(locationId)}/items`, {
        method:"POST", headers:{"content-type":"application/json"},
        body:JSON.stringify({name, quantity, create_only:true}),
      });
      const data = await response.json();
      if (!response.ok) {
        if (response.status === 409 && data.detail?.item_id) {
          existing.href = `/storage?view=inventory&item=${encodeURIComponent(data.detail.item_id)}`;
          existing.hidden = false;
        }
        throw new Error(data.detail?.message || (typeof data.detail === "string" && data.detail) || "Could not add item.");
      }
      dialog.close(name);
    } catch (error) {
      errorText.textContent = error.message || "Could not add item.";
    } finally {
      fields.disabled = cancel.disabled = save.disabled = false;
      save.textContent = "Add item";
    }
  };
  document.body.append(dialog);
  dialog.showModal();
  return new Promise(resolve => {
    dialog.onclose = () => {
      dialog.remove();
      resolve(dialog.returnValue);
    };
  });
};
