/**
 * A sample panel plugin for InvenTree.
 *
 * This plugin file is dynamically loaded,
 * as specified in the plugin/samples/integration/user_interface_sample.py
 *
 * It provides a simple example of how panels can be dynamically rendered,
 * as well as dynamically hidden, based on the provided context.
 */

export function renderPanel(target, data) {

    if (!target) {
        console.error("No target provided to renderPanel");
        return;
    }

    target.innerHTML = `
    <h4>Dynamic Panel Content</h4>

    <p>This panel has been dynamically rendered by the plugin system.</p>
    <p>It can be hidden or displayed based on the provided context.</p>

    <hr>
    <h5>Client Context:</h5>

    <ul>
    <li>Username: ${data.user.username()}</li>
    <li>Is Staff: ${data.user.isStaff() ? "YES": "NO"}</li>
    <li>Model Type: ${data.model}</li>
    <li>Instance ID: ${data.id}</li>
    </ul>
    <hr>
    <h5>Server Context:</h5>
    <ul>
    <li>Server Version: ${data.context.version}</li>
    <li>Plugin Version: ${data.context.plugin_version}</li>
    <li>Random Number: ${data.context.random}</li>
    <li>Time: ${data.context.time}</li>
    </ul>
    `;

}


/**
 * Render a panel on a Part detail page
 */
export function renderPartPanel(target, data) {

    if (!target) {
        console.error("No target provided to renderPartPanel");
        return;
    }

    target.innerHTML = `
    <h4>Part Detail Panel</h4>
    <hr>
    <p>This is a custom panel for a Part detail page</p>
    <button type="button" id="sample-plugin-edit-part">Edit Part</button>
    `;

    // Launch an API form from the plugin, without rendering the modal within the plugin itself
    target.querySelector('#sample-plugin-edit-part').onclick = () => {
        data.forms?.openEdit?.({
            url: 'part/',
            pk: data.id,
            title: 'Edit Part from Plugin',
            fields: {
                name: {},
                description: {},
            },
            successMessage: 'Part updated from plugin',
        });
    };
}



/**
 * Render a panel on a PurchaseOrder detail page
 */
export function renderPoPanel(target, data) {
    if (!target) {
        console.error("No target provided to renderPoPanel");
        return;
    }

    target.innerHTML = `
    <h4>Order Reference: ${data.instance?.reference}</h4>
    <hr>
    <p>This is a custom panel for a PurchaseOrder detail page</p>
    `;
}


/**
 * Render a panel that is only visible to admin users
 */
export function renderAdminOnlyPanel(target, data) {
    if (!target) {
        console.error("No target provided to renderAdminOnlyPanel");
        return;
    }

    target.innerHTML = `Hello Admin user! This panel is only visible to admin users.`;
}


// Dynamically hide the panel based on the provided context
export function isPanelHidden(context) {

    // Hide the panel if the user is not staff
    if (!context?.user?.isStaff()) {
        return true;
    }

    // Only display for active parts
    return context.model != 'part' || !context.instance || !context.instance.active;
}


/**
 * Render a panel on a Part detail page, which displays part information
 * in the same "details" format as the built-in pages.
 *
 * This function accepts a single argument (the plugin context),
 * and returns a React node which is rendered within the panel.
 */
export function renderPartDetailsPanel(context) {

    // The layout functions are not available on older InvenTree versions
    if (!context.layout?.renderDetails) {
        return React.createElement('p', null, 'Details layout is not supported by this version of InvenTree');
    }

    const part = context.instance ?? {};

    return context.layout.renderDetails({
        tables: [
            {
                item: part,
                title: 'Plugin Part Details',
                fields: [
                    { type: 'string', name: 'name', label: 'Name', copy: true },
                    { type: 'string', name: 'IPN', label: 'IPN', copy: true },
                    { type: 'text', name: 'description', label: 'Description' },
                ],
            },
            {
                item: part,
                fields: [
                    { type: 'link', name: 'category', label: 'Category', model: 'partcategory' },
                    { type: 'number', name: 'in_stock', label: 'In Stock', unit: true },
                    { type: 'boolean', name: 'active', label: 'Active' },
                ],
            },
        ],
    });
}
