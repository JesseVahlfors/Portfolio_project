const form = document.getElementById('json-form');
const output = document.getElementById('parse-output');
const outputHeading = document.getElementById('parse-output-heading');
const result = document.querySelector('#result code');
const parseStatus = document.getElementById('parse-status');
const fileInput = document.getElementById('json-file');
const textArea = document.getElementById('json-input');

function showResult(message, isError) {
    output.classList.toggle('demo-error', isError);
    result.textContent = message;
    output.classList.remove('hidden');
    parseStatus.textContent = isError ? message : 'JSON parsed successfully.';
    if (!isError) window.Prism?.highlightElement(result);
}

// form submission

form.addEventListener('submit', async (e) => {
    e.preventDefault();

    if (output.getAttribute('aria-busy') === 'true') return;

    output.setAttribute('aria-busy', 'true');
    outputHeading.textContent = 'Parsing… Last result';
    parseStatus.textContent = 'Parsing JSON...';
    
    const formData = new FormData();
    if (fileInput.files.length > 0) {
        formData.append('json_file', fileInput.files[0]);
    } else {
        formData.append('json_input', textArea.value);
    }


    try  {
        const response = await fetch(form.action, {
            method: 'POST',
            headers:  {
                'X-CSRFToken': csrfToken,
            },
            body: formData,
        });

        const responseText = await response.text();
        let data;
        try {
            data = JSON.parse(responseText);
        } catch (parseError) {
            throw new Error("Invalid JSON response from server:\n" + responseText);
        }

        if (data.status === 'success') {
            showResult(JSON.stringify(data.data, null, 2), false);
        } else {
            showResult(data.message || "Unknown error", true);
        }
    } catch (error) {
        showResult(`Invalid JSON: ${error.message || error}`, true);
    } finally {
        outputHeading.textContent = 'Result';
        output.removeAttribute('aria-busy');
    }
});

// file input handling

document.addEventListener('DOMContentLoaded', () => {
    const fileNameDisplay = document.getElementById('file-name-display');
    const clearButton = document.getElementById('clear-button');
    const pasteJson = document.getElementById('paste-json');
    const inputWarning = document.getElementById('input-warning');

    function syncFileSelection() {
        const file = fileInput.files[0];
        fileNameDisplay.textContent = file ? file.name : 'No file selected';
        pasteJson.hidden = Boolean(file);
        inputWarning.classList.toggle('hidden', !file);
        fileInput.setAttribute('aria-describedby', file
            ? 'file-name-display input-warning'
            : 'file-name-display');
    }

    syncFileSelection();
    fileInput.addEventListener('change', syncFileSelection);

    clearButton.addEventListener('click', () => {
        fileInput.value = '';
        syncFileSelection();
    });
});

// dropdown option handling

document.addEventListener('DOMContentLoaded', () => {
    const dropdown = document.getElementById('json-dropdown');
    if (fileInput.files.length > 0) {

    } else {
        dropdown.addEventListener('change', (event) => {
            textArea.value = event.target.value || '';
        }); 
    }
});
