import CodeIcon from '@mui/icons-material/Code';
import SmartToyIcon from '@mui/icons-material/SmartToy';
import ApiIcon from '@mui/icons-material/Api';

export const builtInCards = [
  {
    id: 'create-agent',
    title: 'Create New Agent',
    description: 'Define tools and behavior for a new AI agent',
    buttonText: 'Start Agent Creation',
    icon: <CodeIcon />, 
    iconColor: 'secondary.main',
    buttonColor: 'secondary',
    defaultOrder: 2,
    onAction: ({ navigate }) => navigate('/create-agent'),
  },
  {
    id: 'saved-agents',
    title: 'View Saved Agents',
    description: 'Browse and manage your previously created agents',
    buttonText: 'Browse Agents',
    icon: <SmartToyIcon />, 
    iconColor: 'success.main',
    buttonColor: 'success',
    defaultOrder: 3,
    onAction: ({ navigate }) => navigate('/agents'),
  },
  {
    id: 'deployed-apis',
    title: 'View Deployed APIs',
    description: 'Browse all agents deployed as REST endpoints.',
    buttonText: 'Browse APIs',
    icon: <ApiIcon />, 
    iconColor: 'info.main',
    buttonColor: 'info',
    defaultOrder: 4,
    onAction: ({ navigate }) => navigate('/deployed-apis'),
  },
];

export const registerBuiltInCards = (registerCard) => builtInCards.forEach((card) => registerCard(card));

export default registerBuiltInCards;