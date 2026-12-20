// The caller supplies the current currency formatter so totals track the UI.
function buildShoppingList(routine, formatPrice) {
  const items = routine.steps.filter(step => step.status === "recommended");
  if (!items.length) return "";
  const lines = items.map((step, index) => {
    const price = formatPrice(step.effective_cost_usd);
    const label = step.link_type === "direct_product" ? t("Товар") : t("Поиск");
    const link = step.product_url ? "\n" + label + " · " + step.product_url : "";
    return (index + 1) + ". " + step.name + " — " + price + link;
  });
  lines.push(t("Итого ≈") + " " + formatPrice(routine.total_new_spend_usd));
  return lines.join("\n\n");
}
