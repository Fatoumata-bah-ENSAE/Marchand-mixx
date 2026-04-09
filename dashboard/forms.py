from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.forms import UserCreationForm


class UserCreateForm(UserCreationForm):
    first_name = forms.CharField(max_length=50,  required=True,  label="Prénom")
    last_name  = forms.CharField(max_length=50,  required=True,  label="Nom")
    email      = forms.EmailField(required=False, label="Email")
    is_staff   = forms.BooleanField(required=False, label="Administrateur")

    class Meta:
        model  = User
        fields = ['username', 'first_name', 'last_name', 'email',
                  'password1', 'password2', 'is_staff']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({'class': 'form-control'})
        self.fields['is_staff'].widget.attrs.update({'class': 'form-check-input'})


class UserEditForm(forms.ModelForm):
    first_name   = forms.CharField(max_length=50,  required=True,  label="Prénom")
    last_name    = forms.CharField(max_length=50,  required=True,  label="Nom")
    email        = forms.EmailField(required=False, label="Email")
    is_staff     = forms.BooleanField(required=False, label="Administrateur")
    new_password = forms.CharField(
        widget=forms.PasswordInput, required=False,
        label="Nouveau mot de passe",
        help_text="Laisser vide pour conserver l'actuel."
    )

    class Meta:
        model  = User
        fields = ['username', 'first_name', 'last_name', 'email', 'is_staff']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name == 'is_staff':
                field.widget.attrs.update({'class': 'form-check-input'})
            else:
                field.widget.attrs.update({'class': 'form-control'})

    def save(self, commit=True):
        user = super().save(commit=False)
        pwd  = self.cleaned_data.get('new_password')
        if pwd:
            user.set_password(pwd)
        if commit:
            user.save()
        return user
