"""M6: a local model narrates a relationship, and cannot state anything uncited.

The model is shown the windows M5 picked, as numbered messages, and must end
every sentence with the numbers of the messages behind it. What it writes is
parsed, not trusted: a sentence without a citation, or citing a number it was
never shown, is rejected and counted — never repaired, because a citation
added after the fact would record a source the model did not use.
"""
