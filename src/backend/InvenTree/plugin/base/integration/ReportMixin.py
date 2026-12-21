"""Plugin mixin class for ReportContextMixin."""

from plugin import PluginMixinEnum


class ReportMixin:
    """Mixin which provides additional context to generated reports.

    This plugin mixin acts as a "shim" when generating reports,
    and can add extra context data to a report template.

    Useful for custom report generation where the report template
    needs some extra information which is not provided by default,
    or some complex logic to generate the report.
    """

    class MixinMeta:
        """Meta options for this mixin."""

        MIXIN_NAME = 'ReportContext'

    def __init__(self):
        """Register mixin."""
        super().__init__()
        self.add_mixin(PluginMixinEnum.REPORT, True, __class__)

    def add_report_context(self, report_instance, model_instance, user, context):
        """Add extra context to the provided report instance.

        By default, this method does nothing.

        Args:
            report_instance: The report template instance which is being rendered
            model_instance: The model instance which initiated the report generation
            user: The user to associate with the generated report (may be None)
            context: The context dictionary to add to (modify in place)

        Note:
            This method may be called more than once for the same item,
            so it should be idempotent.
        """

    def add_label_context(self, label_instance, model_instance, user, context):
        """Add extra context to the provided label instance.

        By default, this method does nothing.

        Args:
            label_instance: The label template instance which is being rendered
            model_instance: The model instance which initiated the label generation
            user: The user to associate with the generated label (may be None)
            context: The context dictionary to add to (modify in place)
        """

    def report_callback(self, template, instance, report, user, **kwargs):
        """Callback function called after a report is generated.

        Arguments:
            template: The ReportTemplate model
            instance: The instance of the target model
            report: The generated report - PDF data (bytes), or a HTML string (str) if REPORT_DEBUG_MODE is enabled
            user: The user to associate with the generated report (may be None)

        The default implementation does nothing.
        """
