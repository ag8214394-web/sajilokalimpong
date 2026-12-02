const axios = require('axios');
const token = process.env.WHATSAPP_ACCESS_TOKEN;
const phoneNumberId = process.env.PHONE_NUMBER_ID;
const recipientPhoneNumber = '+919641272924';
const url = [https://graph.facebook.com/v18.0/$](https://graph.facebook.com/v18.0/$){phoneNumberId}/messages;
const data = {
messaging_product: 'whatsapp',
to: recipientPhoneNumber,
type: 'text',
text: {
body: 'Hello, this is a test message from Replit!'
}
};
const headers = {
'Authorization': Bearer ${token},
'Content-Type': 'application/json'
};
axios.post(url, data, { headers })
.then(response => {
console.log('Message sent successfully:', response.data);
})
.catch(error => {
console.error('Error sending message:', error.response ? error.response.data : error.message);
});

