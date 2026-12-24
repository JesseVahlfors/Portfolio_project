from django import forms


class ContactForm(forms.Form):
    name = forms.CharField(max_length=100, required=True)
    email = forms.EmailField(required=True)
    message = forms.CharField(widget=forms.Textarea, required=True)

    def clean_name(self):
        # Inspect the submitted value before CharField's trimming can hide a line break.
        if any(character in self["name"].data for character in "\r\n"):
            raise forms.ValidationError("Enter your name on a single line.")
        return self.cleaned_data["name"]
