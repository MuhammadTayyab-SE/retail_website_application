# Retail Website design guide

Use this guide for new screens, component changes, and generated mockups. Start with the existing page or closest component. When a ticket supplies an approved reference, use it for that screen and carry over the surrounding application shell.

## Visual foundations

| Element | Retail Admin | Storefront |
| --- | --- | --- |
| Theme | Light workspace and white cards with a navy sidebar | White product surfaces, dark text, and green purchase actions |
| Accent | Use the existing `--accent`, `--accent-hover`, and `--selected` tokens | Use the shared storefront styles. Product detail uses `--product-green`, `--product-green-dark`, and `--product-green-light`. |
| Typography | Use the workspace system font and its existing heading, label, and body styles | Inherit the storefront typeface and page hierarchy |
| Surfaces | Use subtle borders and the existing 8–12 px corner radii for cards and controls | Use the same card treatment within a collection or grid |
| Spacing | Follow the shell and component spacing. Group related fields and leave more space between sections. | Match the page gutters. Keep the card edges, headings, and section actions aligned. |

Use green for the primary action, a bordered treatment for secondary actions, and the existing error color for destructive actions and validation. Keep labels legible in default, hover, focus, selected, and disabled states. Use icons with accessible names when the control has no visible label.

## Storefront

- Reuse the existing product card, price markup, and cart actions across Shop, the homepage, and recommendations. Reserve room for a two-line product name so stock labels and buttons stay aligned. Fit product photos into a consistent frame using `object-fit: contain`.
- Show the active price prominently. Place a smaller struck-through original price after or below it. Put sale badges in the top-right corner of grid and carousel cards. In compact list rows, let prices and small badges wrap. Check narrow cards with long PKR amounts.
- Use the shared green **Add to cart** button with rounded corners on product cards. Keep Shop’s two-card mobile layout where space allows. Let card widths shrink and allow labels to truncate or wrap without horizontal page overflow.
- Keep the product gallery and purchase controls next to each other on desktop and stacked on mobile. Keep product options and quantity controls readable. Show **Total weight** on its own line below **Subtotal** when a selection includes weighed items. Display `1.20 kg` as `1 kg and 200 grams` in the weight summary. Keep decimal quantities in pricing and checkout.
- Keep section titles and **See More** on one line when an action is present. Truncate long titles with an ellipsis while retaining the full text as the accessible name. Link category actions to the corresponding Shop filter.
- Preserve placement-specific banner ratios and links on both desktop and mobile. Omit empty placements from the layout. Keep existing lazy loading for category sections and show loading feedback when a request takes time. Pause moving announcement text on hover and keyboard focus, and respect reduced motion in new animations.

## Retail Admin

- Keep the shared sidebar, top bar, breadcrumbs, and mobile navigation. Group menu links by category in `config/admin_menu.py`: **Catalog**, **Inventory**, **Orders**, **Marketing** (banners, announcements, Deal of the Week, bundle deals and coupons), **Customers**, **Reports**, and **Team & security**. The Settings page repeats the links that change how the store works, grouped in panels.
- Use one page heading and a short description when it helps someone complete the task. Put the primary page action near the heading or with the existing save controls. Match existing card styles and field spacing.
- Place labels above fields in standard forms. Use on/off switches for independent settings such as active status and sale activation. Use checkboxes for selection tasks such as selecting rows for a bulk action. Preserve keyboard focus, accessible labels, Django validation, and submitted values.
- Keep the four product editor steps in order **Basic Info**, **Variants**, **Photos**, and **Availability**. Stack the live preview below the form on smaller screens. Use the compact option, SKU, and price row for variants, with stock and other configuration in the existing sections.
- Keep save actions together and use the established destructive button treatment for Delete. Preserve Django form widgets, permission-based affordances, error messages, and field IDs when adapting a mockup.
- For banner artwork, use the real placement dimensions and show mobile artwork controls for supported placements. Use white backgrounds and consistent framing when generating catalog product images.

## Implementation references

| Use these files | For |
| --- | --- |
| [Shared admin shell](templates/admin/base_site.html) and [admin styles](catalog/templates/retail_admin/admin_styles.html) | Retail Admin navigation, typography, colors, cards, forms, and buttons |
| [Product editor](templates/admin/catalog/product/change_form.html), [Add/Edit Variant](templates/admin/catalog/product/variant_form.html), and [variant styles](catalog/static/catalog/admin/variants.css) | Steps, variant rows, switches, preview, and form actions |
| [Homepage styles](catalog/static/catalog/home02/snapshot.css), [Shop styles](catalog/static/catalog/shop/shop.css), and [product detail styles](catalog/static/catalog/product/product.css) | Storefront sections, shopping grid, and product details |
| [Shared product pricing](catalog/templates/catalog/home02/dynamic/price.html) and [shared cart actions](catalog/templates/catalog/home02/dynamic/card-actions.html) | Card pricing, badges, and purchase actions |
| [Banner styles](catalog/static/catalog/admin/banner.css) and [announcement styles](catalog/static/catalog/admin/homepage-news.css) | Storefront settings screens |

Reuse templates and design tokens before adding styles. Scope page-specific CSS to the relevant page or component. Use Django and existing JavaScript for real data, permissions, and controls. Keep sample products and simulated actions in prototypes or test fixtures.

## Before generating or reviewing a visual

1. Name the route, user task, approved reference, and existing components to reuse. Keep the reference’s scope to the requested screen or component.
2. Show how the layout adapts at approximately 1440 px, 768 px, and 390 px. Review any breakpoint called out in the ticket. Include realistic long names, prices, and category labels.
3. Cover the applicable empty, loading, error, disabled, and populated states. Show what interactive controls do and where save or navigation actions lead.
4. Open the implemented route in a browser. Check alignment, image framing, clipping, overflow, tap targets, keyboard focus, and the main interaction. Capture screenshots at the relevant widths and record any differences from the reference.
