"""Invisible stand-in for the chat page's file selector.

An index cannot simply return None from get_selector_component_ui(): ChatPage
reaches into the first index's gradio components by position
(`self._indices_input[0]` / `[1]`, chat/__init__.py:452) while wiring events,
and an empty list raises IndexError at startup.

So the components have to exist. They mirror FileSelector's three-component
shape, stay hidden, and always mean "search everything".

ChatPage also wraps whatever is returned here in a labelled gr.Accordion, which
would otherwise show up as an empty box in the left panel. The accordion is
created upstream and cannot be configured from here, so it is hidden with a
style rule scoped to the elem_id ChatPage assigns it.
"""

import gradio as gr
from ktem.app import BasePage

# ChatPage numbers the accordions by position; this index is the only one.
#
# Quick Upload is harder: ChatPage renders it whenever any index exists
# (chat/__init__.py:278) and gives the accordion no elem_id. The rule below
# needs both conditions to hold - a direct-child accordion label AND a
# #quick-file descendant - so it can only match that one accordion.
# The "Chat settings" bar goes too: reasoning method, model, language and
# citation style are all fixed for this deployment, and the same controls remain
# available on the Settings page. Hiding rather than removing keeps the gradio
# components alive for the event wiring that reads them.
HIDE_ACCORDION_CSS = """<style>
#index-0 { display: none !important; }
div:has(> .label-wrap):has(#quick-file) { display: none !important; }
#chat-settings-expand { display: none !important; }
</style>"""


class HiddenSelector(BasePage):
    """Placeholder selector: present for event wiring, invisible to the user."""

    def __init__(self, app, index):
        super().__init__(app)
        self._index = index
        self.on_building_ui()

    def default(self):
        return "all", [], 1

    def on_building_ui(self):
        self.style = gr.HTML(HIDE_ACCORDION_CSS)
        self.mode = gr.Radio(
            value="all",
            choices=[("Search All", "all")],
            container=False,
            visible=False,
        )
        self.selector = gr.Dropdown(
            value=[], choices=[], multiselect=True, container=False, visible=False
        )
        self.selector_user_id = gr.State(value=1)
        # State, not JSON: submit_msg iterates this as a list of (name, id)
        # pairs (chat/__init__.py:903), and gr.JSON hands the value over
        # serialized, which makes that loop walk a string character by
        # character. State passes the python object through untouched.
        self.selector_choices = gr.State(value=[])

    def as_gradio_component(self):
        return [self.mode, self.selector, self.selector_user_id]

    def get_selected_ids(self, components):
        """No scoping - every query searches the whole pgvector table."""
        return None
